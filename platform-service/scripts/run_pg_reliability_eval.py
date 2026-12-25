#!/usr/bin/env python3
"""Run the actual Spring queue against a disposable loopback-only PostgreSQL cluster."""

import json
import os
import secrets
import socket
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT.parent / "docs/eval_reports/devagent_queue_reliability"


def main():
    executable = shutil.which("initdb")
    if not executable:
        raise RuntimeError("Add the PostgreSQL 16.16 bin directory to PATH")
    pg_bin = Path(executable).parent
    with tempfile.TemporaryDirectory(prefix="devagent-pg-") as tmp:
        db = Path(tmp) / "cluster"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        password = secrets.token_urlsafe(30)
        pw = Path(tmp) / "pw"
        pw.write_text(password)
        subprocess.run(
            [
                pg_bin / "initdb",
                "-D",
                db,
                "-U",
                "review",
                "--auth-host=scram-sha-256",
                "--auth-local=trust",
                "--pwfile",
                pw,
                "--no-locale",
                "-E",
                "UTF8",
            ],
            check=True,
        )
        pg = [pg_bin / "pg_ctl", "-D", db, "-w"]
        results = ROOT / "target/queue-results.json"
        results.unlink(missing_ok=True)
        try:
            subprocess.run(
                pg + ["-l", Path(tmp) / "log", "-o", f"-p {port} -h 127.0.0.1 -k {tmp}", "start"], check=True
            )
            # Reproduce existing status constraints before Hibernate adds the remaining application columns.
            psql = [
                pg_bin / "psql",
                "-X",
                "-v",
                "ON_ERROR_STOP=1",
                "-h",
                tmp,
                "-p",
                str(port),
                "-U",
                "review",
                "-d",
                "postgres",
            ]
            legacy = """
                CREATE TABLE platform_review_records (
                    id uuid PRIMARY KEY, repository_id uuid NOT NULL, pr_number integer, head_sha varchar(80),
                    status varchar(16) NOT NULL CHECK (status IN ('PENDING','RUNNING','COMPLETED','FAILED')));
                CREATE TABLE platform_action_drafts (
                    id uuid PRIMARY KEY, repository_id uuid NOT NULL, target_number integer, review_record_id uuid,
                    status varchar(40) NOT NULL CHECK (status IN ('PENDING_CONFIRMATION','APPROVED_AND_EXECUTED',
                        'EXECUTION_FAILED','REJECTED','CANCELLED')));
            """
            subprocess.run(psql, input=legacy, text=True, check=True)
            subprocess.run(psql + ["-f", ROOT / "scripts/upgrade_review_queue.sql"], check=True)
            env = dict(
                os.environ,
                DEVAGENT_EPHEMERAL_PG="true",
                SPRING_DATASOURCE_URL=f"jdbc:postgresql://127.0.0.1:{port}/postgres",
                SPRING_DATASOURCE_DRIVER="org.postgresql.Driver",
                SPRING_DATASOURCE_USERNAME="review",
                SPRING_DATASOURCE_PASSWORD=password,
                SPRING_JPA_DDL_AUTO="update",
            )
            subprocess.run(["mvn", "-Dtest=ReviewQueuePostgresIT", "test"], cwd=ROOT, env=env, check=True)
            data = json.loads(results.read_text())
            assert len(data) == 8
        finally:
            if (db / "postmaster.pid").exists():
                subprocess.run(pg + ["stop", "-m", "fast"], check=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.with_suffix(".json").write_text(json.dumps({"postgres": "16.16", "tests": data}, indent=2) + "\n")
    lines = [
        "# Review queue reliability",
        "",
        "PostgreSQL 16.16 ran all eight Spring integration tests on a disposable cluster.",
        "The database started with legacy status constraints and applied the review queue migration before startup.",
        "The engine was mocked. Saved calls count avoided engine reviews, each of which could make multiple model calls.",
        "",
        "| Scenario | Observed results |",
        "|---|---|",
    ]
    for key, row in data.items():
        values = ", ".join(f"{k.replace('_', ' ')} = {v}" for k, v in sorted(row.items()))
        lines.append(f"| {key.replace('_', ' ')} | {values} |")
    lines.extend(
        [
            "",
            "The restart test interrupts two blocked executor threads with shutdownNow and counts discarded work.",
            "The durable run abandons two claims and starts fresh pollers after lease expiry. The database stays online.",
            "The push storm overlaps one blocked request with 49 newer heads. The rate test uses two 429s per recoverable job and a persistent 503.",
            "",
            "Reproduce with `python platform-service/scripts/run_pg_reliability_eval.py`.",
            "",
        ]
    )
    REPORT.with_suffix(".md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
