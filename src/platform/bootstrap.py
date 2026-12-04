"""Optional, idempotent administrator provisioning from operator-controlled secrets."""
import os
import re
from datetime import datetime, timezone
from sqlalchemy import select
from src.platform import storage as db

KEYS = (
    "PLATFORM_INITIAL_ADMIN_EMAIL",
    "PLATFORM_INITIAL_ADMIN_NAME",
    "PLATFORM_INITIAL_ORGANIZATION",
    "PLATFORM_INITIAL_ADMIN_SALT",
    "PLATFORM_INITIAL_ADMIN_PASSWORD_HASH",
)


def provision_initial_admin(engine, environ=None):
    env = os.environ if environ is None else environ
    supplied = [env.get(key, "") for key in KEYS]
    if not any(supplied):
        return None
    if any(not isinstance(value, str) or not value.strip() for value in supplied):
        raise RuntimeError("Configuração do administrador inicial incompleta.")
    email, name, organization, salt, password_hash = [value.strip() for value in supplied]
    email = email.lower()
    if (len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
            or len(name) > 100 or len(organization) > 120
            or not re.fullmatch(r"[a-f0-9]{32}", salt)
            or not re.fullmatch(r"[a-f0-9]{64}", password_hash)):
        raise RuntimeError("Configuração do administrador inicial inválida.")
    with engine.begin() as connection:
        existing = connection.execute(select(db.users).where(db.users.c.email == email)).mappings().first()
        if existing:
            return dict(existing)
        if connection.execute(select(db.users.c.id).limit(1)).first():
            raise RuntimeError("Já existem usuários; o administrador inicial não foi criado.")
        from uuid import uuid4
        user = {
            "id": str(uuid4()), "tenant_id": str(uuid4()), "organization": organization,
            "email": email, "salt": salt, "password_hash": password_hash,
        }
        connection.execute(db.users.insert().values(**user))
        connection.execute(db.events.insert().values(
            id=str(uuid4()), tenant_id=user["tenant_id"], user_id=user["id"],
            created_at=datetime.now(timezone.utc).isoformat(),
            action="organization_created", subject_id=user["tenant_id"],
        ))
        return user
