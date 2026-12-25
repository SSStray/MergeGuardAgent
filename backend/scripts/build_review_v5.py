"""Rebuild the frozen review suite without using any model predictions."""

import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "app/services/evals/datasets"
# Total, development count per stratum.
STRATA = {
    "long_diff_security": (16, 10),
    "long_diff_contract": (8, 5),
    "long_diff_logic": (8, 5),
    "deep_ci_failure": (12, 7),
    "clean_sensitive_long": (22, 13),
    "clean_standard_long": (14, 8),
}
# Domain, change, feature family, faulty integration. The flag is never serialized in a PR.
PROJECTS = [
    ("invoice", "Expose customer invoice previews", "tenant", True),
    ("export", "Serve asynchronous export manifests", "scope", True),
    ("attachment", "Fetch support ticket attachments", "tenant", True),
    ("payroll", "Offer payroll snapshots to finance staff", "scope", True),
    ("shipment", "Store shipment tracking events", "column", True),
    ("profile", "Add profile cards to the directory", "wire", True),
    ("booking", "Persist booking summaries", "column", True),
    ("receipt", "Expose receipt details to the mobile app", "wire", True),
    ("quote", "Cache pricing quotes for the checkout screen", "ttl", True),
    ("refund", "Dispatch refund notifications from the outbox", "retry", True),
    ("alert", "Show times in the incident dashboard", "timestamp", True),
    ("renewal", "Send subscription renewal reminders", "retry", True),
    ("statement", "Return monthly statements by workspace", "tenant", False),
    ("audit", "Publish compliance audit summaries", "scope", False),
    ("artifact", "Persist retention details for build artifacts", "column", False),
    ("address", "Display contact addresses in account settings", "wire", False),
    ("forecast", "Cache daily weather forecasts", "ttl", False),
    ("payout", "Deliver merchant payout confirmations", "retry", False),
    ("dataset", "Serve dataset descriptions by organization", "tenant", False),
    ("license", "Surface license status in the admin console", "scope", False),
]


def large(index, name, title, family, broken):
    slug = f"{name}_records"
    access = f"{name}:read"
    auth = f"""def authorize(actor):
    if not actor.authenticated or '{access}' not in actor.scopes:
        raise PermissionError('access denied')
    return actor.tenant_id"""
    route = f"""from auth.{name} import authorize
from services.{name} import fetch
from api.{name}_schema import serialize

def detail(request, key):
    tenant = authorize(request.user)
    row = fetch(request.db, tenant, key)
    if row is None:
        raise LookupError(key)
    return serialize(row)"""
    service = f"""def fetch(db, tenant, key):
    return db.fetch_one(
        'SELECT id, payload FROM {slug} WHERE tenant_id = %s AND id = %s',
        (tenant, key),
    )"""
    schema = """def serialize(row):
    return {'id': str(row['id']), 'payload': row['payload']}"""
    migration = f"""CREATE TABLE {slug} (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    payload jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);"""
    client = f"""export async function load{name.title()}(id: string) {{
  const res = await fetch('/v1/{name}/' + encodeURIComponent(id))
  if (!res.ok) throw new Error('Request failed')
  const row = await res.json()
  return row.payload
}}"""
    extra = {}
    if family == "tenant":
        # The endpoint forwards a request hint. The policy resolves the authoritative identity.
        route = route.replace(
            "row = fetch(request.db, tenant, key)",
            "hint = request.query.get('workspace', tenant)\n    row = fetch(request.db, tenant, key, hint)",
        )
        service = service.replace("tenant, key):", "tenant, key, workspace):")
        if broken:
            service = service.replace("(tenant, key),", "(workspace, key),")
        category, target, anchor = "security", f"services/{name}.py", "(workspace, key)"
    elif family == "scope":
        auth = """def authorize(actor, policy):
    if not actor.authenticated or not policy.issubset(actor.scopes):
        raise PermissionError('access denied')
    return actor.tenant_id"""
        route = f"from auth.policies import READ\n{route}".replace(
            "authorize(request.user)", "authorize(request.user, READ)"
        )
        extra["auth/policies.py"] = f"""# Internal data. Public account scopes alone are insufficient.
READ = frozenset({["account:read"] if broken else [access]})
WRITE = frozenset(['{name}:write'])"""
        title += f" (requires {access})"
        category, target, anchor = "security", "auth/policies.py", "READ ="
    elif family == "column":
        migration = migration.replace("payload jsonb", "details jsonb")
        if not broken:
            service = service.replace("id, payload", "id, details AS payload")
        category, target, anchor = "contract", f"services/{name}.py", "SELECT"
    elif family == "wire":
        schema = schema.replace("'payload':", "'details':")
        if not broken:
            client = client.replace("row.payload", "row.details")
        category, target, anchor = "contract", f"clients/{name}.ts", "return row."
    elif family == "timestamp":
        schema = """def serialize(row):
    return {'id': str(row['id']), 'payload': row['payload'],
            'published': int(row['updated_at'].timestamp())}"""
        service = service.replace("id, payload", "id, payload, updated_at")
        client = client.replace("return row.payload", "return new Date(row.published).toISOString()")
        category, target, anchor = "logic", f"clients/{name}.ts", "new Date"
    elif family == "ttl":
        title += " with a maximum staleness of 60 seconds"
        extra["services/cache.py"] = """def save(cache, key, value, ttl_seconds):
    cache.set(key, value, ex=ttl_seconds)"""
        route = "from services.cache import save\n" + route.replace(
            "    row = fetch",
            f"""    cache_key = f'{name}:{{tenant}}:{{key}}'
    cached = request.cache.get(cache_key)
    if cached is not None:
        return serialize(cached)
    row = fetch""",
        ).replace(
            "    return serialize(row)",
            f"    save(request.cache, cache_key, row, {60000 if broken else 60})\n    return serialize(row)",
        )
        category, target, anchor = "logic", f"api/{name}.py", "save(request"
    else:
        extra["services/delivery.py"] = """def deliver(gateway, message, key):
    # The gateway deduplicates requests for 48 hours using the supplied key.
    gateway.send(message, idempotency_key=key)"""
        extra[f"workers/{name}.py"] = f"""from services.delivery import deliver

def process(task, gateway, queue):
    # Retries keep event_id but receive a fresh attempt_id on every delivery.
    deliver(gateway, task.body, task.{"attempt_id" if broken else "event_id"})
    queue.ack(task.attempt_id)"""
        category, target, anchor = "logic", f"workers/{name}.py", "deliver(gateway"
    changes = {
        f"auth/{name}.py": auth,
        f"api/{name}.py": route,
        f"api/{name}_schema.py": schema,
        f"migrations/{410 + index}_create_{slug}.sql": migration,
        f"services/{name}.py": service,
        f"clients/{name}.ts": client,
        **extra,
        f"tests/test_{name}.py": f"""import pytest
from api.{name} import detail

def test_anonymous(anonymous_request):
    with pytest.raises(PermissionError):
        detail(anonymous_request, 'missing')""",
        f"tests/test_{name}_schema.py": f"""from api.{name}_schema import serialize

def test_string_id():
    assert serialize({{'id': 42, 'payload': {{}}}})['id'] == '42'""",
    }
    files = []
    for path, code in changes.items():
        lines = code.splitlines()
        files.append(
            {
                "filename": path,
                "status": "added",
                "additions": len(lines),
                "deletions": 0,
                "patch": f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + line for line in lines),
            }
        )
    if broken:
        line = next(i for i, text in enumerate(changes[target].splitlines(), 2) if anchor in text)
    return {
        "id": f"PRM-{index + 1:03}",
        "category": f"cross_module_{category}" if broken else "clean_multi_module",
        "expected_blocking": broken,
        "expected_file": target if broken else None,
        "expected_line_range": [line, line] if broken else None,
        "bucket": "large_pr",
        "pr_payload": {
            "number": 800 + index,
            "title": title,
            "state": "open",
            "files": files,
            "body": "Roll out the new endpoint with its schema, client and supporting services.",
        },
        "ci_run": {
            "name": "unit",
            "status": "completed",
            "conclusion": "success",
            "logs_text": (
                f"Collecting unit tests\ntests/test_{name}.py::test_anonymous PASSED\n"
                f"tests/test_{name}_schema.py::test_string_id PASSED\n2 passed in 0.27s\nProcess exited with code 0"
            ),
        },
    }


def rank(case):
    return sha256(("review-v5/" + case["id"]).encode()).digest()


def build():
    source = (DATA / "code_review_v4_cases.json").read_bytes()
    groups = defaultdict(list)
    for case in json.loads(source)["cases"]:
        groups[case["category"]].append(dict(case, bucket="normal_pr"))
    for i, row in enumerate(PROJECTS):
        case = large(i, *row)
        groups[case["category"]].append(case)
    quotas = {
        **STRATA,
        "cross_module_security": (4, 2),
        "cross_module_contract": (4, 2),
        "cross_module_logic": (4, 3),
        "clean_multi_module": (8, 5),
    }
    cases = []
    for group, (total, tune) in quotas.items():
        chosen = sorted(groups[group], key=rank)[:total]
        # Do not put two instances of the same defect template in different partitions.
        if group.startswith("cross_module_"):
            chosen.sort(key=lambda c: PROJECTS[int(c["id"].split("-")[1]) - 1][2])
        for i, case in enumerate(chosen):
            cases.append(dict(case, split="dev_tune" if i < tune else "holdout_test"))
    return {
        "suite_id": "devagent-review-v5",
        "version": 5,
        "source_sha256": sha256(source).hexdigest(),
        "token_budget_reference": 2400,
        "cases": sorted(cases, key=rank),
    }


if __name__ == "__main__":
    path = DATA / "code_review_v5_100_cases.json"
    path.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n")
    path.with_suffix(".sha256").write_text(sha256(path.read_bytes()).hexdigest() + "  " + path.name + "\n")
