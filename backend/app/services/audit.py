from flask import request, session

from app.models import AuditEvent, db
from app.services.common import utc_now


def record_event(module, action, detail="", *, actor=None):
    try:
        actor = actor or session.get("user_id")
        address = request.remote_addr or ""
        username = session.get("username", "anónimo")[:80]
        role = session.get("role", "")[:20]
    except RuntimeError:
        actor = actor
        address = ""
        username = "sistema"
        role = "sistema"
    if len(address) > 45:
        address = ""
    event = AuditEvent(
        occurred_at=utc_now(),
        user_id=int(actor) if actor else None,
        username=username,
        role=role,
        module=module[:40],
        action=action[:80],
        detail=str(detail)[:1000],
        ip_address=address,
    )
    db.session.add(event)
    return event
