"""Scan deployable sources without emitting credentials or inspecting private env files."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRETS = re.compile(
    r"(?:sk[-][a-zA-Z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{25,}|AKIA[A-Z0-9]{16}|"
    r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|"
    r"(?i:\b(?:llm_api_key|api_key|github_write_token|jwt_secret|internal_service_token|token_encryption_key)"
    r"\s*(?::[^=\n]+)?\s*=\s*[\"'][^\n'\"]{6,}['\"]))"
)
LABELS = re.compile(
    r"CRV\d+-\d+|PRM-\d{3}|expected_blocking|expected_line_range|holdout_test|dev_tune|"
    r"long_diff_(?:logic|security|contract)|clean_(?:sensitive|standard)_long|deep_ci_failure|"
    r"code_review_v\d|skill_optimizer|code_review_benchmark|(?i:swrbench|swrench)|"
    r"ground_truth_changes|change_resolve_info|change_introduced|introducing_snippet"
)


def verify():
    count = 0
    for folder in [ROOT / "backend/app", ROOT / "platform-service/src/main"]:
        for file in folder.rglob("*"):
            if file.suffix not in {".py", ".java", ".yml", ".properties", ".md", ".json"}:
                continue
            if {"tests", "evals"}.intersection(file.relative_to(folder).parts):
                continue
            text = file.read_text()
            for label, regex in [("credential", SECRETS), ("benchmark", LABELS)]:
                if regex.search(text):
                    raise RuntimeError(f"Potential {label} in {file.relative_to(ROOT)}")
            count += 1
    print(f"Checked {count} runtime source and configuration files. No benchmark or credential markers.")


if __name__ == "__main__":
    verify()
