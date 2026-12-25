from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.schemas.analysis import CIDebugOutput, PRReviewOutput
from app.services.evidence_offload import OffloadedEvidenceArtifact
from app.services.llm.client import LLMClient


ModelT = TypeVar("ModelT", bound=BaseModel)

REPAIR_SYSTEM_PROMPT = """你是 DevAgent 的结构化输出局部修复器。
输入包含：已通过校验的冻结字段（不要修改）、校验失败或违背业务规则的字段清单，以及具体报错原因。
约束要求：
- merge_recommendation 只能是以下 4 个枚举之一："建议合入" | "修改后合入" | "暂缓" | "拒绝"；若存在 P1/P2 阻断项或 has_failed_ci=true，严禁输出"建议合入"。
- review_findings 每项必须包含：severity("P1"|"P2"|"P3"), title(str), evidence(str), required_action(str), blocking(bool，P1/P2 必须为 true)。
- blocking_issues 为字符串数组；存在 P1/P2 时不能为空。
- files_need_attention 为字符串数组，且每项必须属于 allowed_files。
- confidence 为 0.0~1.0 之间的浮点数。
请只输出需要修复的字段组成的合法 JSON 对象，不要修改已验证通过的字段，也不要编造上下文不存在的文件或行号。"""


@dataclass
class ValidationViolation:
    field: str
    kind: str  # "schema" | "business_rule" | "grounding"
    message: str


@dataclass
class RepairResult:
    data: dict[str, Any]
    initial_valid: bool
    final_valid: bool
    repaired_fields: list[str] = field(default_factory=list)
    preserved_fields: list[str] = field(default_factory=list)
    violations_before: list[dict[str, str]] = field(default_factory=list)
    violations_after: list[dict[str, str]] = field(default_factory=list)
    repair_mode: str = "none"  # "none" | "llm_partial_repair" | "deterministic_partial_repair" | "fallback"
    llm_meta: dict[str, Any] | None = None
    grounding_stats: dict[str, Any] = field(default_factory=dict)


# Cite patch-relative lines for diffs, and native line numbers for logs and checkouts.
CITATION_PATTERN = re.compile(
    r"(?<![\w./-])(?P<repo>repo:)?(?P<path>[\w./@+$-]+)\s*:\s*"
    r"(?P<start>-?\d+)(?:\s*-\s*(?P<end>-?\d+))?(?![0-9A-Za-z_-])"
)


def resolve_diff_filename(name: str, artifact: OffloadedEvidenceArtifact) -> str | None:
    if not name:
        return None
    if name in artifact.diff_files:
        return name
    matches = [filename for filename in artifact.diff_files if filename.endswith("/" + name)]
    return matches[0] if len(matches) == 1 else None


def _covers_range(windows: list[dict[str, Any]], start: int, end: int) -> bool:
    """Check the union of overlapping or adjacent intervals without expanding a range."""
    cursor = start
    intervals = [(w.get("start_line", w.get("line")), w.get("end_line", w.get("line"))) for w in windows]
    for left, right in sorted((a, b) for a, b in intervals if isinstance(a, int) and isinstance(b, int)):
        if left > cursor:
            break
        cursor = max(cursor, right + 1)
        if cursor > end:
            return True
    return False


def verify_citation_grounding(
    payload: dict[str, Any] | None = None,
    diff_artifact: OffloadedEvidenceArtifact | None = None,
    ci_artifact: OffloadedEvidenceArtifact | None = None,
    inspected_diff_windows: list[dict[str, Any]] | None = None,
    inspected_ci_windows: list[dict[str, Any]] | None = None,
    inspected_repo_windows: list[dict[str, Any]] | None = None,
    require_read_window: bool = False,
) -> tuple[list[ValidationViolation], dict[str, Any]]:
    """Check source, bounds and read coverage. No inference about the meaning of a line."""
    violations = []
    total = verified = out_of_range = unread = ungrounded = 0
    findings = (payload or {}).get("review_findings")
    for idx, finding in enumerate(findings if isinstance(findings, list) else []):
        if not isinstance(finding, dict) or str(finding.get("severity")).upper() not in {"P1", "P2"}:
            continue
        field_name = f"review_findings[{idx}].evidence"
        # Quoted source can include numeric slices like [1:-1]. These are not
        # citations unless a numeric filename actually occurs in the diff.
        matches = [
            m for m in CITATION_PATTERN.finditer(str(finding.get("evidence") or ""))
            if m["repo"] or not m["path"].lstrip("-").isdigit()
            or (diff_artifact and resolve_diff_filename(m["path"], diff_artifact))
        ]
        errors = []
        if not matches:
            errors.append("Missing line citation for blocking finding")
        for match in matches:
            total += 1
            path = match["path"]
            source = match.group()[:240]
            if match["repo"]:
                windows = inspected_repo_windows
                relevant = [w for w in windows or [] if w.get("filename") == path]
                limit = max((w.get("total_lines") or w.get("end_line") or w.get("line") or 0
                             for w in relevant), default=None)
            elif path == "ci_log":
                windows = inspected_ci_windows
                relevant = windows or []
                limit = ci_artifact.total_lines if ci_artifact and ci_artifact.kind == "ci_log" else None
            else:
                windows = inspected_diff_windows
                filename = resolve_diff_filename(path, diff_artifact) if diff_artifact else None
                relevant = [w for w in windows or [] if w.get("filename") == filename]
                limit = len(diff_artifact.diff_files[filename].lines) if diff_artifact and filename else None
            if limit is None:
                errors.append(f"Unknown or ambiguous citation source: {source}")
                continue
            try:
                start = int(match["start"])
                end = int(match["end"] or match["start"])
            except ValueError:  # excessive digits in model output
                start = end = 0
            if not 1 <= start <= end <= limit:
                out_of_range += 1
                errors.append(f"Citation out of range (1-{limit}): {source}")
            elif require_read_window and windows is not None and not _covers_range(relevant, start, end):
                unread += 1
                errors.append(f"Unread citation: {source}")
            else:
                verified += 1
        if errors:
            ungrounded += 1
            violations.extend(ValidationViolation(field_name, "grounding", message) for message in errors)

    return violations, {
        "total_citations": total, "verified_citations": verified, "unverified_citations": total - verified,
        "out_of_range_citations": out_of_range, "unread_citations": unread,
        "ungrounded_findings": ungrounded, "grounding_rate": verified / total if total else float(not ungrounded),
    }


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def check_pr_review_business_rules(
    payload: dict[str, Any],
    *,
    allowed_files: set[str] | None = None,
    has_failed_ci: bool = False,
) -> list[ValidationViolation]:
    """Deterministic business/merge-policy invariants on top of JSON Schema."""
    violations: list[ValidationViolation] = []
    findings = _list(payload.get("review_findings"))
    blocking_findings = [
        item
        for item in findings
        if isinstance(item, dict)
        and (str(item.get("severity") or "").upper() in {"P1", "P2"} or item.get("blocking") is True)
    ]
    blocking_issues = [str(item).strip() for item in _list(payload.get("blocking_issues")) if str(item).strip()]
    recommendation = str(payload.get("merge_recommendation") or "").strip()

    # Invariant 1: Any P1/P2 finding must mark blocking=True and be reflected in blocking_issues.
    for idx, item in enumerate(findings):
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "").upper()
        if severity in {"P1", "P2"} and item.get("blocking") is not True:
            violations.append(
                ValidationViolation(
                    field=f"review_findings[{idx}].blocking",
                    kind="business_rule",
                    message=f"{severity} 级发现必须设置 blocking=true",
                )
            )
        if severity in {"P1", "P2"} and not str(item.get("evidence") or "").strip():
            violations.append(
                ValidationViolation(
                    field=f"review_findings[{idx}].evidence",
                    kind="business_rule",
                    message=f"{severity} 级阻断项必须包含可核验的代码/日志证据",
                )
            )

    if blocking_findings and not blocking_issues:
        violations.append(
            ValidationViolation(
                field="blocking_issues",
                kind="business_rule",
                message="存在 P1/P2 审查发现时，blocking_issues 不能为空",
            )
        )

    # Invariant 2: Blocking issues or failed CI MUST forbid "建议合入".
    if (blocking_findings or blocking_issues or has_failed_ci) and recommendation == "建议合入":
        violations.append(
            ValidationViolation(
                field="merge_recommendation",
                kind="business_rule",
                message="存在阻断项或失败 CI 时，禁止输出 merge_recommendation='建议合入'",
            )
        )

    # Invariant 3: files_need_attention must not hallucinate non-existent filenames.
    if allowed_files:
        invalid_files = [
            str(name)
            for name in _list(payload.get("files_need_attention"))
            if str(name).strip() and str(name).strip() not in allowed_files
        ]
        if invalid_files:
            violations.append(
                ValidationViolation(
                    field="files_need_attention",
                    kind="business_rule",
                    message=f"包含不在当前 PR 变更列表中的虚构文件：{invalid_files}",
                )
            )

    # Invariant 4: No performative approval without basis.
    summary = str(payload.get("summary") or "").strip().lower()
    if summary in {"", "looks good", "lgtm", "没什么问题", "ok"}:
        violations.append(
            ValidationViolation(
                field="summary",
                kind="business_rule",
                message="summary 不能为空或使用表演性同意（looks good / LGTM）",
            )
        )

    return violations


def validate_schema_fields(model_cls: type[ModelT], payload: dict[str, Any]) -> list[ValidationViolation]:
    try:
        model_cls.model_validate(payload)
        return []
    except ValidationError as exc:
        violations: list[ValidationViolation] = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc") or ["root"])
            violations.append(
                ValidationViolation(
                    field=loc,
                    kind="schema",
                    message=str(err.get("msg") or "invalid value"),
                )
            )
        return violations


class PartialFieldRepairer:
    """Localize schema, policy and citation errors while preserving valid fields."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm

    async def validate_and_repair_pr_review(
        self,
        raw_output: dict[str, Any],
        fallback: dict[str, Any],
        *,
        allowed_files: set[str] | None = None,
        has_failed_ci: bool = False,
        allow_llm_repair: bool = True,
        system_prefix: str = "",
        diff_artifact: OffloadedEvidenceArtifact | None = None,
        ci_artifact: OffloadedEvidenceArtifact | None = None,
        inspected_diff_windows: list[dict[str, Any]] | None = None,
        inspected_ci_windows: list[dict[str, Any]] | None = None,
        inspected_repo_windows: list[dict[str, Any]] | None = None,
        require_read_window: bool = False,
    ) -> RepairResult:
        evidence = (diff_artifact, ci_artifact, inspected_diff_windows, inspected_ci_windows, inspected_repo_windows)

        def validate(data: dict[str, Any]) -> tuple[list[ValidationViolation], dict[str, Any]]:
            errors = validate_schema_fields(PRReviewOutput, data)
            errors.extend(check_pr_review_business_rules(data, allowed_files=allowed_files, has_failed_ci=has_failed_ci))
            stats = {}
            if any(source is not None for source in evidence):
                grounding, stats = verify_citation_grounding(data, *evidence, require_read_window=require_read_window)
                errors.extend(grounding)
            return errors, stats

        candidate = dict(raw_output or {})
        before, initial_stats = validate(candidate)
        failing = sorted({v.field.split(".")[0].split("[")[0] for v in before if v.field != "root"})
        preserved = sorted(set(candidate).intersection(PRReviewOutput.model_fields).difference(failing))
        if not before:
            return RepairResult(
                data=PRReviewOutput.model_validate(candidate).model_dump(), initial_valid=True,
                final_valid=True, preserved_fields=preserved, grounding_stats=initial_stats,
            )

        working = dict(candidate)
        llm_meta = None
        mode = "deterministic_partial_repair"
        if allow_llm_repair and self.llm is not None and getattr(self.llm, "api_key", None):
            request = {
                "frozen_valid_fields": {k: candidate[k] for k in preserved},
                "failing_fields": failing,
                "invalid_values": {k: candidate.get(k) for k in failing},
                "violations": [v.__dict__ for v in before],
                "allowed_files": sorted(allowed_files or []),
                "has_failed_ci": has_failed_ci,
            }
            bad_indices = {int(v.field.split("[")[1].split("]")[0]) for v in before if v.kind == "grounding"}
            if bad_indices:
                request["inspected_windows"] = [
                    {"anchor": w.get("anchor"), "content": w.get("content")}
                    for windows in evidence[2:] for w in windows or []
                ]
            try:
                patch, llm_meta = await self.llm.chat_json_with_meta(
                    system_prefix + REPAIR_SYSTEM_PROMPT, request, timeout=75.0, max_retries=5,
                )
            except Exception as exc:
                patch, llm_meta = {}, {"ok": False, "error": type(exc).__name__}
            if isinstance(patch, dict):
                working.update({key: patch[key] for key in failing if key in patch})
                if bad_indices:
                    # A citation failure cannot be "fixed" by deleting or downgrading a blocker.
                    original = candidate["review_findings"]
                    proposed = _list(patch.get("review_findings"))
                    corrected = list(original)
                    if len(proposed) == len(original):
                        for idx in bad_indices:
                            item = proposed[idx]
                            if isinstance(item, dict) and isinstance(item.get("evidence"), str):
                                corrected[idx] = {**original[idx], "evidence": item["evidence"]}
                    working["review_findings"] = corrected
                remaining, _ = validate(working)
                if not remaining:
                    mode = "llm_partial_repair"

        if mode == "deterministic_partial_repair":
            # There is no deterministic substitute for missing evidence. Keep the
            # original finding if a model supplied a second invalid citation.
            if all(v.kind == "grounding" for v in before):
                return RepairResult(
                    data=PRReviewOutput.model_validate(candidate).model_dump(),
                    initial_valid=False, final_valid=False, preserved_fields=preserved,
                    violations_before=[v.__dict__ for v in before],
                    violations_after=[v.__dict__ for v in before],
                    grounding_stats=initial_stats, repair_mode="unresolved_grounding", llm_meta=llm_meta,
                )
            working = self._deterministic_repair_pr_fields(
                working, fallback, failing_fields=set(failing),
                allowed_files=allowed_files, has_failed_ci=has_failed_ci,
            )
            for key in preserved:
                # Newly normalized findings can require a stricter recommendation or blockers.
                if key == "merge_recommendation" and candidate[key] == "建议合入" and working["blocking_issues"]:
                    continue
                if key == "blocking_issues" and not candidate[key] and working["blocking_issues"]:
                    continue
                working[key] = candidate[key]

        if validate_schema_fields(PRReviewOutput, working):
            mode = "fallback"
            working = dict(fallback)
            preserved = []
            failing = sorted(PRReviewOutput.model_fields)
        after, stats = validate(working)
        if not any(v.kind == "schema" for v in after):
            working = PRReviewOutput.model_validate(working).model_dump()
        unresolved = {v.field.split(".")[0].split("[")[0] for v in after}
        return RepairResult(
            data=working, initial_valid=False, final_valid=not after,
            repaired_fields=[k for k in failing if k not in unresolved], preserved_fields=preserved,
            violations_before=[v.__dict__ for v in before], violations_after=[v.__dict__ for v in after],
            repair_mode=mode, llm_meta=llm_meta, grounding_stats=stats,
        )

    def _deterministic_repair_pr_fields(
        self,
        working: dict[str, Any],
        fallback: dict[str, Any],
        *,
        failing_fields: set[str],
        allowed_files: set[str] | None,
        has_failed_ci: bool,
    ) -> dict[str, Any]:
        repaired = {**fallback, **working}

        # Normalize findings
        raw_findings = repaired.get("review_findings")
        if not isinstance(raw_findings, list) or not raw_findings or "review_findings" in failing_fields:
            source = raw_findings if isinstance(raw_findings, list) and raw_findings else fallback.get("review_findings") or []
            fixed_findings: list[dict[str, Any]] = []
            for item in source:
                if not isinstance(item, dict):
                    continue
                raw_sev = str(item.get("severity") or item.get("level") or "P3").strip().upper()
                sev_map = {
                    "P1": "P1", "CRITICAL": "P1", "HIGH": "P1", "BLOCKER": "P1", "高": "P1", "严重": "P1",
                    "P2": "P2", "MEDIUM": "P2", "MODERATE": "P2", "WARNING": "P2", "中": "P2",
                    "P3": "P3", "LOW": "P3", "INFO": "P3", "NIT": "P3", "低": "P3",
                }
                sev = sev_map.get(raw_sev, "P3")
                title = str(item.get("title") or item.get("summary") or item.get("issue") or "未命名审查发现").strip()
                evidence = str(item.get("evidence") or item.get("location") or item.get("reason") or "缺少可核验证据，请人工复核。").strip()
                action = str(
                    item.get("required_action")
                    or item.get("suggestion")
                    or item.get("fix")
                    or item.get("recommendation")
                    or item.get("action")
                    or "请补充修复或验证记录。"
                ).strip()
                blocking = True if sev in {"P1", "P2"} else bool(item.get("blocking", False))
                fixed_findings.append(
                    {
                        "severity": sev,
                        "title": title,
                        "evidence": evidence,
                        "required_action": action,
                        "blocking": blocking,
                    }
                )
            repaired["review_findings"] = fixed_findings or fallback.get("review_findings") or []

        # Ensure blocking_issues mirrors P1/P2 findings
        blockers = [str(item).strip() for item in _list(repaired.get("blocking_issues")) if str(item).strip()]
        for f in repaired.get("review_findings") or []:
            if isinstance(f, dict) and (f.get("severity") in {"P1", "P2"} or f.get("blocking")):
                msg = f"{f.get('title')}：{f.get('required_action')}"
                if msg not in blockers:
                    blockers.append(msg)
        repaired["blocking_issues"] = list(dict.fromkeys(blockers))

        # Enforce merge_recommendation enum and merge policy
        valid_recs = {"建议合入", "修改后合入", "暂缓", "拒绝"}
        rec = str(repaired.get("merge_recommendation") or "").strip()
        if rec not in valid_recs:
            rec = str(fallback.get("merge_recommendation") or "暂缓")
        if (repaired["blocking_issues"] or has_failed_ci) and rec == "建议合入":
            rec = "暂缓" if has_failed_ci else "修改后合入"
            repaired["recommendation_reason"] = (
                "存在失败 CI 信号，需修复并恢复流水线后再评估合入。"
                if has_failed_ci
                else "存在 P1/P2 阻断项，完成修复或补充验证后方可合入。"
            )
        repaired["merge_recommendation"] = rec

        # Clamp confidence
        try:
            conf = float(repaired.get("confidence", fallback.get("confidence", 0.6)))
        except (TypeError, ValueError):
            conf = float(fallback.get("confidence", 0.6))
        repaired["confidence"] = round(max(0.0, min(1.0, conf)), 2)

        # Clean hallucinated files (also unwrap dict entries like {"file": "..."} emitted by loose prompts)
        if allowed_files:
            extracted_files: list[str] = []
            for raw_item in _list(repaired.get("files_need_attention")):
                if isinstance(raw_item, dict):
                    val = str(raw_item.get("filename") or raw_item.get("file") or raw_item.get("path") or "").strip()
                else:
                    val = str(raw_item).strip()
                if val and val in allowed_files:
                    extracted_files.append(val)
            repaired["files_need_attention"] = list(dict.fromkeys(extracted_files)) or [
                str(f) for f in (fallback.get("files_need_attention") or []) if str(f) in allowed_files
            ]

        # Fix empty or performative summary
        summary = str(repaired.get("summary") or "").strip()
        if summary.lower() in {"", "looks good", "lgtm", "没什么问题", "ok"}:
            repaired["summary"] = str(fallback.get("summary") or "已完成 PR 风险审查。")

        # Ensure list fields are lists of strings
        for list_field in [
            "plan",
            "executed_steps",
            "key_changes",
            "risk_points",
            "review_checklist",
            "test_suggestions",
            "files_need_attention",
            "review_comments",
        ]:
            val = repaired.get(list_field)
            if not isinstance(val, list):
                repaired[list_field] = list(fallback.get(list_field) or [])
            else:
                repaired[list_field] = [str(item).strip() for item in val if str(item).strip()]

        return repaired


def validate_ci_debug_output(payload: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        return CIDebugOutput.model_validate(payload).model_dump()
    except ValidationError:
        merged = {**fallback, **{k: v for k, v in (payload or {}).items() if v is not None}}
        if merged.get("failure_type") not in {"test", "build", "lint", "dependency", "permission", "environment", "unknown"}:
            merged["failure_type"] = fallback.get("failure_type", "unknown")
        try:
            merged["confidence"] = max(0.0, min(1.0, float(merged.get("confidence", 0.6))))
        except (TypeError, ValueError):
            merged["confidence"] = float(fallback.get("confidence", 0.6))
        return CIDebugOutput.model_validate(merged).model_dump()
