import os
import sys

from werkzeug.security import generate_password_hash

from app import create_app
from app.models import AdminPermission, Company, Sequence, User, db, PERMISSION_KEYS
from app.services.common import utc_now


def configured(name, default=None):
    value = os.environ.get(name, default or "").strip()
    if not value:
        raise RuntimeError(f"Falta configurar {name}; revisa .env.example.")
    return value


def configured_bootstrap_password(name):
    password = configured(name)
    normalized = password.casefold()
    weak_markers = ("password", "qwerty", "123456", "replace-with", "change-me", "changeme")
    if len(password) < 12 or len(set(password)) < 6 or any(
        marker in normalized for marker in weak_markers
    ):
        raise RuntimeError(
            f"{name} debe tener al menos 12 caracteres, variedad suficiente y no usar patrones predecibles."
        )
    return password


def create_bootstrap_user(*, role, email, username, full_name, password, permissions=()):
    user = db.session.query(User).filter_by(email=email.lower()).one_or_none()
    if user:
        if user.role != role:
            raise RuntimeError(f"{email} ya existe con un rol distinto.")
        return user
    user = User(
        email=email.lower(),
        username=username.lower(),
        full_name=full_name,
        password_hash=generate_password_hash(password),
        role=role,
        is_active=True,
        must_change_password=True,
    )
    if role == "admin":
        user.permissions.extend(AdminPermission(permission=key) for key in permissions)
    db.session.add(user)
    db.session.flush()
    return user


def seed():
    app = create_app()
    with app.app_context():
        db.create_all()
        root_password = configured_bootstrap_password("BOOTSTRAP_ROOT_PASSWORD")
        admin_password = configured_bootstrap_password("BOOTSTRAP_ADMIN_PASSWORD")
        if root_password == admin_password:
            raise RuntimeError("BOOTSTRAP_ROOT_PASSWORD y BOOTSTRAP_ADMIN_PASSWORD deben ser distintas.")
        root = create_bootstrap_user(
            role="root",
            email=configured("BOOTSTRAP_ROOT_EMAIL", "root@fundaprofaces.local"),
            username=configured("BOOTSTRAP_ROOT_USERNAME", "root"),
            full_name=configured("BOOTSTRAP_ROOT_NAME", "Supervisor Fundaprofaces"),
            password=root_password,
        )
        admin = create_bootstrap_user(
            role="admin",
            email=configured("BOOTSTRAP_ADMIN_EMAIL", "admin@fundaprofaces.local"),
            username=configured("BOOTSTRAP_ADMIN_USERNAME", "admin"),
            full_name=configured("BOOTSTRAP_ADMIN_NAME", "Administrador Fundaprofaces"),
            password=admin_password,
            permissions=PERMISSION_KEYS,
        )
        if not db.session.get(Company, 1):
            company = Company(
                id=1,
                name=configured("COMPANY_NAME", "FUNDAPROFACES"),
                address=os.environ.get("COMPANY_ADDRESS", "").strip(),
                phone=os.environ.get("COMPANY_PHONE", "").strip(),
                email=os.environ.get("COMPANY_EMAIL", "").strip(),
                ticket_message=os.environ.get("COMPANY_TICKET_MESSAGE", "").strip(),
                payment_destinations={},
                updated_at=utc_now(),
            )
            db.session.add(company)

        for name in ("facturas", "compras", "cierres"):
            if not db.session.get(Sequence, name):
                db.session.add(Sequence(name=name, value=0))
        db.session.commit()
        print(f"Seed aplicado. root={root.username}; admin={admin.username}; sin datos de prueba.")


if __name__ == "__main__":
    try:
        seed()
    except Exception as error:
        print(f"Error al aplicar seed: {error}", file=sys.stderr)
        raise
