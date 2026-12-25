import hashlib
import hmac
from collections import OrderedDict
from threading import Lock

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Repository
from app.db.session import SessionLocal
from app.schemas.repos import RepoSyncRequest
from app.services.repos_sync import sync_repository_by_id

router = APIRouter()
_deliveries: OrderedDict[str, None] = OrderedDict()
_delivery_lock = Lock()


def _duplicate_delivery(delivery_id: str | None) -> bool:
    if not delivery_id:
        return False
    with _delivery_lock:
        if delivery_id in _deliveries:
            _deliveries.move_to_end(delivery_id)
            return True
        _deliveries[delivery_id] = None
        if len(_deliveries) > 1000:
            _deliveries.popitem(last=False)
        return False


def verify_signature(body: bytes, signature: str | None) -> None:
    if not (settings.github_webhook_secret or "").strip():
        raise HTTPException(status_code=503, detail="GitHub webhook secret 未配置，拒绝未验签请求")
    if not signature or not signature.startswith("sha256="):
        raise HTTPException(status_code=401, detail="缺少 GitHub webhook 签名")
    expected = hmac.new(settings.github_webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    actual = signature.removeprefix("sha256=")
    if not actual.isascii() or not hmac.compare_digest(expected, actual):
        raise HTTPException(status_code=401, detail="GitHub webhook 签名无效")


def find_repo_by_full_name(full_name: str) -> Repository | None:
    db: Session = SessionLocal()
    try:
        return db.query(Repository).filter(Repository.full_name == full_name).one_or_none()
    finally:
        db.close()


@router.post("/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str | None = Header(default=None),
    x_hub_signature_256: str | None = Header(default=None),
    x_github_delivery: str | None = Header(default=None),
) -> dict:
    body = await request.body()
    verify_signature(body, x_hub_signature_256)
    payload = await request.json()
    repository = payload.get("repository") or {}
    full_name = repository.get("full_name")
    if not full_name:
        return {"delivery_id": x_github_delivery, "accepted": False, "reason": "payload.repository.full_name is missing"}

    repo = find_repo_by_full_name(full_name)
    if repo is None:
        return {"delivery_id": x_github_delivery, "accepted": False, "reason": f"{full_name} is not connected"}

    response = {"accepted": True, "event": x_github_event, "repo_id": str(repo.id), "delivery_id": x_github_delivery}
    if _duplicate_delivery(x_github_delivery):
        return {**response, "deduplicated": True}
    if x_github_event in {"issues", "pull_request", "workflow_run", "push", "check_suite", "check_run"}:
        background_tasks.add_task(sync_repository_by_id, repo.id, RepoSyncRequest(limit=settings.auto_sync_limit))
        return {**response, "action": "sync_scheduled"}

    return {**response, "action": "ignored"}
