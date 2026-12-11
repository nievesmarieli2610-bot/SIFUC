from typing import cast

from werkzeug.security import generate_password_hash
from sqlalchemy import or_

from app.models import AdminPermission, AuditEvent, Company, User, db, PERMISSION_KEYS
from app.services.audit import record_event
from app.services.common import utc_now
from app.services.security import revoke_user_sessions
from app.services.validators import (
    normalize_bank_code,
    normalize_bank_name,
    normalize_venezuelan_identity,
    normalize_venezuelan_mobile,
)


def _payment_mobile_form_values(destinations: object) -> dict[str, str]:
    if not isinstance(destinations, dict):
        destinations = {}
    destinations = cast(dict[str, object], destinations)
    mobile = destinations.get("Pago Móvil", {})
    if not isinstance(mobile, dict):
        mobile = {}
    mobile = cast(dict[str, object], mobile)
    values = {
        "bank": str(mobile.get("bank") or ""),
        "bank_code": str(mobile.get("bank_code") or ""),
        "phone": str(mobile.get("phone") or ""),
        "identity": str(mobile.get("identity") or ""),
    }
    if values["phone"]:
        try:
            values["phone"] = normalize_venezuelan_mobile(values["phone"])
        except ValueError:
            pass
    if values["identity"]:
        try:
            values["identity"] = normalize_venezuelan_identity(values["identity"])
        except ValueError:
            pass
    return values


def list_users():
    rows = db.session.scalars(db.select(User).order_by(User.role, User.full_name)).all()
    return [{
        "id": user.id,
        "name": user.full_name,
        "email": user.email,
        "username": user.username,
        "role": user.role,
        "status": "Eliminado" if user.is_deleted else ("Activo" if user.is_active else "Inactivo"),
        "is_deleted": user.is_deleted,
        "deleted_at": user.deleted_at.isoformat() if user.deleted_at else None,
        "deleted_by": user.deleted_by_user.full_name if user.deleted_by_user else None,
        "permissions": [item.permission for item in user.permissions],
    } for user in rows]


def save_admin_user(payload, actor_id, user_id=None):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del usuario no son válidos.")
    full_name = str(payload.get("name") or "").strip()[:150]
    email = str(payload.get("email") or "").strip().lower()[:254]
    username = str(payload.get("username") or email.split("@", 1)[0]).strip().lower()[:80]
    permissions = payload.get("permissions", [])
    if not full_name or "@" not in email or not username:
        raise ValueError("Nombre, correo y usuario son obligatorios.")
    if not isinstance(permissions, list) or set(permissions) - set(PERMISSION_KEYS):
        raise ValueError("La lista de permisos contiene valores no permitidos.")
    if len(set(permissions)) != len(permissions):
        raise ValueError("No repitas permisos.")
    try:
        if user_id is None:
            password = str(payload.get("password") or "")
            if len(password) < 8:
                raise ValueError("La contraseña inicial debe tener al menos 8 caracteres.")
            if db.session.scalar(db.select(User.id).where(or_(User.email == email, User.username == username))):
                raise ValueError("Ya existe un usuario con ese correo o nombre de acceso.")
            user = User(
                username=username,
                email=email,
                full_name=full_name,
                password_hash=generate_password_hash(password),
                role="admin",
                is_active=True,
                must_change_password=True,
            )
            db.session.add(user)
            db.session.flush()
            action = "usuario_admin_creado"
        else:
            user = db.session.execute(
                db.select(User).where(User.id == user_id).with_for_update()
            ).scalar_one_or_none()
            if user is None:
                raise LookupError("No se encontró el usuario.")
            if user.role != "admin":
                raise ValueError("La cuenta root está protegida.")
            if user.is_deleted:
                raise ValueError("La cuenta eliminada se conserva en el historial y no se puede modificar.")
            duplicate = db.session.scalar(db.select(User.id).where(
                or_(User.email == email, User.username == username),
                User.id != user.id,
            ))
            if duplicate:
                raise ValueError("Ya existe otro usuario con ese correo o nombre de acceso.")
            user.full_name = full_name
            user.email = email
            user.username = username
            password_reset = bool(payload.get("password"))
            if password_reset:
                password = str(payload["password"])
                if len(password) < 8:
                    raise ValueError("La contraseña debe tener al menos 8 caracteres.")
                user.password_hash = generate_password_hash(password)
                user.must_change_password = True
                user.updated_at = utc_now()
                revoke_user_sessions(user)
            if "active" in payload:
                user.is_active = bool(payload["active"])
                if not user.is_active:
                    revoke_user_sessions(user)
            action = "usuario_admin_clave_restablecida" if password_reset else "usuario_admin_actualizado"
        user.permissions.clear()
        user.permissions.extend(AdminPermission(permission=key) for key in sorted(set(permissions)))
        detail = f"{user.username} · permisos: {', '.join(sorted(set(permissions)))}"
        if user_id is not None and password_reset:
            detail = f"{detail} · contraseña restablecida; cambio obligatorio al próximo acceso"
        record_event("usuarios", action, detail, actor=actor_id)
        db.session.commit()
        return user.id
    except Exception:
        db.session.rollback()
        raise


def delete_admin_user(user_id, actor_id):
    try:
        user = db.session.execute(
            db.select(User).where(User.id == user_id).with_for_update()
        ).scalar_one_or_none()
        if user is None:
            raise LookupError("No se encontró el usuario.")
        if user.role == "root":
            raise ValueError("La cuenta root principal no se puede eliminar.")
        if user.id == actor_id:
            raise ValueError("No puedes eliminar tu propia cuenta.")
        if user.is_deleted:
            raise ValueError("La cuenta ya está eliminada.")
        actor = db.session.get(User, actor_id)
        user.is_deleted = True
        user.is_active = False
        user.deleted_at = utc_now()
        user.deleted_by = actor_id
        revoke_user_sessions(user)
        record_event(
            "usuarios",
            "usuario_admin_eliminado",
            f"{user.username} · eliminado por {actor.username if actor else actor_id} · registro conservado",
            actor=actor_id,
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def get_company() -> dict[str, object]:
    company = db.session.get(Company, 1)
    if company is None:
        raise RuntimeError("No se ha configurado la empresa. Ejecuta seed.py.")
    destinations = cast(dict[str, object], company.payment_destinations or {})
    return {
        "name": company.name,
        "address": company.address,
        "phone": company.phone,
        "email": company.email,
        "ticket_message": company.ticket_message,
        "payment_destinations": destinations,
        "payment_mobile": _payment_mobile_form_values(destinations),
    }


def update_company(payload: object, actor_id: int) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise ValueError("Los datos institucionales no son válidos.")
    payload = cast(dict[str, object], payload)
    company = db.session.get(Company, 1)
    if company is None:
        raise RuntimeError("No se ha configurado la empresa. Ejecuta seed.py.")
    fields = {
        "name": ("name", 160),
        "address": ("address", 250),
        "phone": ("phone", 50),
        "email": ("email", 254),
        "ticket_message": ("ticket_message", 250),
    }
    try:
        if not str(payload.get("name") or "").strip():
            raise ValueError("El nombre institucional es obligatorio.")
        for key, (attribute, max_length) in fields.items():
            if key in payload:
                setattr(company, attribute, str(payload[key]).strip()[:max_length])
        if "payment_destinations" in payload:
            raise ValueError("Edita Pago Móvil mediante los campos bancarios del formulario.")
        if "payment_mobile" in payload:
            mobile = payload["payment_mobile"]
            if not isinstance(mobile, dict):
                raise ValueError("Los datos de Pago Móvil no son válidos.")
            mobile = cast(dict[str, object], mobile)
            bank = normalize_bank_name(mobile.get("bank", ""))
            bank_code = normalize_bank_code(mobile.get("bank_code", ""))
            phone = mobile.get("phone") or ""
            identity = mobile.get("identity") or ""
            if not isinstance(phone, str) or not isinstance(identity, str):
                raise ValueError("El celular y el RIF o cédula deben ser texto.")
            if any((bank, bank_code, phone.strip(), identity.strip())):
                if not bank or not phone.strip() or not identity.strip():
                    raise ValueError("Completa banco, celular y RIF o cédula para configurar Pago Móvil.")
                phone = normalize_venezuelan_mobile(phone)
                identity = normalize_venezuelan_identity(identity)
            if company.payment_destinations is not None and not isinstance(company.payment_destinations, dict):
                raise ValueError("Los datos de pago guardados no tienen el formato esperado.")
            stored_destinations = cast(
                dict[str, object] | None,
                company.payment_destinations,
            )
            destinations = dict(stored_destinations or {})
            mobile_destination = destinations.get("Pago Móvil", {})
            if not isinstance(mobile_destination, dict):
                mobile_destination = {}
            else:
                mobile_destination = cast(dict[str, object], dict(mobile_destination))
            for key, value in (
                ("bank", bank),
                ("bank_code", bank_code),
                ("phone", phone.strip()),
                ("identity", identity),
            ):
                if value:
                    mobile_destination[key] = value
                else:
                    mobile_destination.pop(key, None)
            if mobile_destination:
                destinations["Pago Móvil"] = mobile_destination
            else:
                destinations.pop("Pago Móvil", None)
            company.payment_destinations = destinations
        record_event("empresa", "datos_empresa_actualizados", company.name, actor=actor_id)
        db.session.commit()
        return get_company()
    except Exception:
        db.session.rollback()
        raise


def list_audit_events(start=None, end=None, module=None, search=None, limit=500):
    query = db.select(AuditEvent).order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
    if start:
        query = query.where(AuditEvent.occurred_at >= start)
    if end:
        query = query.where(AuditEvent.occurred_at < end)
    if module:
        query = query.where(AuditEvent.module == module)
    rows = db.session.scalars(query.limit(limit)).all()
    if search:
        needle = search.strip().lower()
        rows = [row for row in rows if needle in f"{row.username} {row.module} {row.action} {row.detail}".lower()]
    return [{
        "date": row.occurred_at.strftime("%Y-%m-%d %H:%M:%S"),
        "user": row.username,
        "role": row.role,
        "module": row.module,
        "event": row.action,
        "detail": row.detail,
    } for row in rows]
