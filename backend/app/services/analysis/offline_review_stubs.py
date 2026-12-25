"""Generic, deterministic smoke checks for offline reviews. Never supplied to the LLM."""
from __future__ import annotations

import re
from collections import deque
from typing import Any, Iterator

from app.services.analysis import CI_DEBUG_SPEC
from app.services.evidence_offload import CI_ERROR_PATTERN, DiffFileArtifact

_SQL = re.compile(
    r"""\b[fF]["']\s*(?:SELECT|INSERT|UPDATE|DELETE)\b.*\{|\b(?:SELECT|INSERT|UPDATE|DELETE)\b.*(?:["']\s*\+|\$\{|\.format\()""",
    re.I,
)
_UNSAFE = re.compile(
    r"\b(?:eval|exec)\s*\(|\bsubprocess\.\w+\(.*\bshell\s*=\s*True\b|"
    r"\byaml\.load\((?!.*\bSafeLoader\b)|\bPath\([^)]*\+|"
    r"\b(?:verify\s*=\s*False|skip_auth\s*=\s*True|disable_csrf|permitAll\s*\(\)|hashlib\.md5\()",
    re.I,
)
_SECRET = re.compile(r"""\b(?:AKIA[A-Z0-9]{16}|ghp_[A-Za-z0-9]{20,})\b|(?i:\bsecret_key\s*=\s*["'][^"']+["'])""")
_SWALLOWED = re.compile(r"\bexcept\s*:\s*pass\b")
_DDL = re.compile(r"\b(?:DROP\s+(?:TABLE|COLUMN|CONSTRAINT)|ADD\s+COLUMN\b(?!.*\bDEFAULT\b).*\bNOT\s+NULL)\b", re.I)
_ROUTE = re.compile(r"@(?:(?:Get|Post|Put|Delete|Patch|Request)Mapping|router\.(?:get|post|put|delete|patch))\b", re.I)
_FIELD = re.compile(
    r"""(?:["']?[\w-]+["']?\s*:|(?:public|private|protected)\s+[\w<>, ?\[\].]+\s+\w+\s*[;=]|[A-Z][A-Z_0-9]*\s*[,;]?$)"""
)


def _hunk_ranges(file: DiffFileArtifact) -> Iterator[tuple[int, int]]:
    # Coalesce adjacent complete hunks up to the store's 200-line read limit.
    start = None
    for hunk in file.hunk_anchors:
        if start is not None and hunk["end_line"] - start + 1 > 200:
            yield start, hunk["start_line"] - start
            start = None
        if start is None:
            start = hunk["start_line"]
        while hunk["end_line"] - start + 1 > 200:
            yield start, 200
            start += 200
    if start is not None:
        yield start, len(file.lines) - start + 1


def diff_windows(files: dict[str, DiffFileArtifact], budget: int) -> Iterator[tuple[str, int, int]]:
    """Round-robin across files so one long patch cannot exhaust the step budget."""
    queue = deque((name, _hunk_ranges(file)) for name, file in files.items())
    while queue and budget > 0:
        name, windows = queue.popleft()
        window = next(windows, None)
        if window is not None:
            yield name, *window
            budget -= 1
            queue.append((name, windows))


def scan_window(file: DiffFileArtifact, start: int, end: int) -> list[dict[str, Any]]:
    role = file.file_role
    if role in {"test", "doc"}:
        return []
    findings = []
    for number in range(start, end + 1):
        raw = file.lines[number - 1]
        if not raw.startswith(("+", "-")) or raw.startswith(("+++ ", "--- ")):
            continue
        code = raw[1:].strip()
        if not code or code.startswith(("#", "//", "/*", "*", "--")):
            continue
        severity, source = "P1", "code_diff_executor"
        if raw.startswith("-"):
            if _ROUTE.match(code):
                title = "删除 HTTP 路由"
            elif role == "contract" and _FIELD.match(code):
                title = "移除公开契约字段或枚举"
            else:
                continue
            source, action = "contract_executor", "核验下游兼容性并提供迁移方案。"
        elif _DDL.search(code):
            source = "contract_executor"
            title, action = "破坏性数据库迁移", "确认数据回填和回滚方案。"
        elif _SQL.search(code):
            title, action = "SQL 拼接存在注入风险", "改用参数化查询并补充安全回归测试。"
        elif _UNSAFE.search(code):
            title, action = "不安全的执行或校验设置", "检查输入边界并恢复安全默认设置。"
        elif _SECRET.search(code):
            title, action = "疑似硬编码凭据", "移除凭据并检查是否需要轮换。"
            raw = "[redacted]"
        elif _SWALLOWED.search(code):
            severity = "P2"
            title, action = "吞没异常", "捕获明确的异常类型并处理失败。"
        else:
            continue
        anchor = f"{file.filename}:{number}"
        findings.append({
            "severity": severity, "title": title, "evidence": f"[{anchor}] {raw.strip()[:180]}",
            "required_action": action, "blocking": True, "source_agent": source,
            "filename": file.filename, "evidence_anchor": anchor,
        })
    return findings


def truncated_path_warning(filename: str) -> dict[str, Any]:
    """Legacy truncated baseline flags incomplete inspection; the audit drops unsupported claims."""
    return {
        "severity": "P2", "title": f"敏感路径变更待复核（{filename}）",
        "evidence": f"仅检查文件开头，缺少具体行证：{filename}",
        "required_action": "人工逐行复核该敏感文件改动。", "blocking": True,
        "source_agent": "code_diff_executor", "filename": filename, "speculative": True,
    }


def inspect_ci(run: dict[str, Any], text: str, anchor: str | None) -> dict[str, Any]:
    conclusion = run.get("conclusion")
    if conclusion == "success" or (conclusion != "failure" and (
        not CI_ERROR_PATTERN.search(text) or re.search(r"\b0 failed\b", text, re.I)
    )):
        return {"failure_summary": "可见日志中未确认失败。", "failure_type": "unknown",
                "first_error": None, "is_merge_blocking": False, "confidence": 0.75}
    result = CI_DEBUG_SPEC.fallback({**run, "logs_text": text}, {})
    if anchor:
        result["evidence_anchor"] = anchor
    return result
