"""Ringkasan kesehatan layanan untuk dasbor Super Admin: detak worker, antrean job, dan catatan pemantauan terakhir."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import AuditLog, Job, WorkerHeartbeat


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def service_status(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    fresh_after = now - timedelta(seconds=max(60, 3 * get_settings().worker_heartbeat_seconds))
    workers = []
    for row in db.scalars(select(WorkerHeartbeat).where(WorkerHeartbeat.seen_at > now - timedelta(hours=1))
                          .order_by(WorkerHeartbeat.started_at)).all():
        workers.append({"id": row.worker_id, "alive": _aware(row.seen_at) > fresh_after, "status": row.status,
                        "jobs_done": row.jobs_done, "seen_seconds": int((now - _aware(row.seen_at)).total_seconds())})
    counts = dict(db.execute(select(Job.status, func.count(Job.id)).where(Job.status.in_(["pending", "running"]))
                             .group_by(Job.status)).all())
    oldest = _aware(db.scalar(select(func.min(Job.created_at)).where(Job.status == "pending")))
    alert = db.scalar(select(AuditLog).where(AuditLog.action == "pemantauan").order_by(AuditLog.created_at.desc()).limit(1))
    return {
        "workers": workers,
        "alive": sum(1 for w in workers if w["alive"]),
        "pending": counts.get("pending", 0),
        "running": counts.get("running", 0),
        "oldest_minutes": int((now - oldest).total_seconds() // 60) if oldest else None,
        "alert": alert,
        "alert_open": bool(alert and alert.detail.startswith("Masalah")),
    }
