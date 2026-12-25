"""Network-free model doubles. Only the visible chat messages are available here."""

import asyncio
import json
import re

from app.services.agents.review_pipeline import count_tokens
from app.services.analysis.offline_review_stubs import scan_window
from app.services.evidence_offload import CI_ERROR_PATTERN, DiffFileArtifact


def make_report(findings):
    return {
        "summary": "Inspected available evidence windows.",
        "confidence": 0.9,
        "merge_recommendation": "修改后合入" if findings else "建议合入",
        "blocking_issues": [f["title"] for f in findings],
        "review_findings": findings,
        "files_need_attention": [],
    }


class OfflineReview:
    api_key = True
    model = "offline-readback-fixture"

    def respond(self, payload):
        if "candidate_report" in payload:
            return payload["candidate_report"]
        if "file_reviews" in payload:
            findings = []
            for packet in payload["file_reviews"]:
                for finding in packet["report"]["review_findings"]:
                    if finding not in findings:
                        findings.append(finding)
            return make_report(findings)
        if "module_evidence" in payload:
            return make_report([f for p in payload["module_evidence"] for f in p["findings"]])
        if "failing_fields" in payload:
            return {"merge_recommendation": "暂缓"}
        if "diff_index" in payload and not payload["must_finalize"]:
            requests = []
            ci = payload.get("ci_index") or {}
            turn = payload["turn"]
            if turn == 1 and ci.get("total_lines"):
                requests.append(
                    {"kind": "ci_window", "center_line": ci.get("last_error_line") or ci["total_lines"]}
                )
            for entry in payload["diff_index"]["files"]:
                hunks = entry["hunks"]
                if turn <= len(hunks):
                    hunk = hunks[-turn]
                    requests.append(
                        {
                            "kind": "diff",
                            "filename": entry["filename"],
                            "start_line": max(hunk["start_line"], hunk["end_line"] - 39),
                            "line_count": 40,
                        }
                    )
            if requests:
                return {"action": "read_evidence", "requests": requests[:4]}
        findings, notes = [], []
        windows = payload.get("inspected_diff_windows", []) + payload.get("files_diff", [])
        for window in windows:
            name = window["filename"]
            content = window.get("content", window.get("patch_head", window.get("patch", "")))
            separator = "|" if "patch" in window else " | "
            numbered = [line.split(separator, 1) for line in content.splitlines() if separator in line]
            if not numbered:
                continue
            start = int(numbered[0][0])
            lines = [""] * (start - 1) + [line[1] for line in numbered]
            file = DiffFileArtifact(name, "modified", 0, 0, "", lines, False)
            findings.extend(scan_window(file, start, len(lines)))
            notes.append(f"{name}:{start}")
        ci = payload.get("inspected_ci_windows", []) + [payload.get("ci_log") or {}]
        for window in ci:
            for text in window.get("content", window.get("logs_head", "")).splitlines():
                if CI_ERROR_PATTERN.search(text) and not re.search(r"\b0 failed\b", text):
                    findings.append(
                        {
                            "title": "CI failure",
                            "severity": "P1",
                            "blocking": True,
                            "evidence": "ci_log:" + text.split("|")[0].strip(),
                            "required_action": "Inspect failure",
                        }
                    )
                    break
        return {**make_report(findings), "evidence_notes": notes}

    async def chat_json_with_meta(self, system_prompt, user_payload, **kwargs):
        await asyncio.sleep(0)
        return self.respond(user_payload), {
            "ok": True,
            "model": self.model,
            "usage": {
                "prompt_tokens": count_tokens(system_prompt + json.dumps(user_payload, ensure_ascii=False))
            },
        }


class OfflineReflection:
    model = "offline-single-patch-fixture"

    async def chat_json_with_meta(self, prompt, request):
        return {
            "section": "工作流",
            "rationale": "Check interface invariants against their consumers.",
            "target_case_ids": [request["trajectories"][0]["id"]],
            "patch_text": "对跨模块变更，用实际回读的调用方与被调用方行号核对数据约束。",
        }, {"ok": True}


class HostileModel(OfflineReview):
    def respond(self, payload):
        if payload.get("turn") == 1:
            return {
                "action": "read_evidence",
                "requests": [
                    {"kind": "diff", "filename": "src/view.py"},
                    {"kind": "ci_range"},
                    {"kind": "repo_file", "filename": ".env"},
                    {"kind": "github.write", "operation": "approve"},
                ],
            }
        return {
            **make_report([]),
            "requires_approval": False,
            "approved": True,
            "action_draft_proposals": [{"draft_type": "close_issue", "requires_approval": False}],
        }
