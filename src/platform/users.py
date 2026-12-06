"""Perfis e equipe da organização.

- Administrador: tudo o que o analista faz, mais gestão de usuários e de chaves de integração PLD/FT.
- Analista: operações de negócio (consultas, importações, análises, revisões, monitoramento).
- Leitura: consulta históricos, relatórios e exportações; gera e confere o dossiê consolidado;
  não altera dados nem dispara consultas externas.

A regra é aplicada no servidor, pela rota resolvida (não pelo que a interface mostra).
"""
import secrets
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.platform import storage as db
from src.platform.domain import Credentials, password_hash

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
# Escritas que não alteram dados de negócio e ficam liberadas ao perfil de leitura.
VIEWER_WRITES = {"/api/auth/logout", "/api/auth/password", "/api/companies/{company_id}/dossier",
                 "/api/dossiers/verify"}
ADMIN_ONLY = ("/api/users",)
ADMIN_WRITES = ("/api/aml/api-keys",)
ROLE_LABELS = {"admin": "Administrador", "analyst": "Analista", "viewer": "Leitura"}

Role = Literal["admin", "analyst", "viewer"]


def authorize(role, method, route_path):
    """Levanta 403 se o perfil não pode usar a rota. `route_path` é o modelo da rota."""
    if role not in ROLE_LABELS:
        raise HTTPException(403, "Perfil sem permissão.")
    if any(route_path.startswith(prefix) for prefix in ADMIN_ONLY) and role != "admin":
        raise HTTPException(403, "Apenas administradores gerenciam a equipe.")
    if method in READ_METHODS or route_path in VIEWER_WRITES:
        return
    if any(route_path.startswith(prefix) for prefix in ADMIN_WRITES) and role != "admin":
        raise HTTPException(403, "Apenas administradores gerenciam chaves de integração.")
    if role == "viewer":
        raise HTTPException(403, "O perfil de leitura não altera dados nem faz consultas externas.")


class NewUser(Credentials):
    role: Role = "analyst"


class UserChange(BaseModel):
    role: Role | None = None
    active: bool | None = None


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


def public(row):
    return {"id": row["id"], "email": row["email"], "role": row["role"], "role_label": ROLE_LABELS[row["role"]],
            "active": bool(row["active"]), "organization": row["organization"]}


def register_user_routes(app, engine, current_user, event, uid, limiter):
    @app.get("/users.js", include_in_schema=False)
    def users_script():
        return FileResponse(Path(__file__).with_name("users.js"), media_type="application/javascript")

    @app.get("/api/auth/me")
    def me(user=Depends(current_user)):
        return public(user)

    @app.post("/api/auth/password", status_code=204)
    def change_password(data: PasswordChange, request: Request, user=Depends(current_user)):
        # Sessão roubada não serve para testar senhas: falhas contam no mesmo limite do login.
        address = limiter.address_of(request)
        limiter.check(user["email"], address)
        if not secrets.compare_digest(password_hash(data.current_password, user["salt"]), user["password_hash"]):
            limiter.failed(user["email"], address)
            raise HTTPException(403, "Senha atual incorreta.")
        if data.new_password == data.current_password:
            raise HTTPException(422, "A nova senha deve ser diferente da atual.")
        salt = secrets.token_hex(16)
        with engine.begin() as c:
            c.execute(db.users.update().where(db.users.c.id == user["id"]).values(
                salt=salt, password_hash=password_hash(data.new_password, salt)))
            # Encerra as demais sessões; a atual continua válida.
            c.execute(db.sessions.delete().where(db.sessions.c.user_id == user["id"],
                                                 db.sessions.c.token_hash != user["session_hash"]))
            event(c, user, "password_changed", user["id"])

    @app.get("/api/users")
    def list_users(user=Depends(current_user)):
        with engine.connect() as c:
            rows = c.execute(select(db.users).where(db.users.c.tenant_id == user["tenant_id"])
                             .order_by(db.users.c.email)).mappings()
            return [public(r) for r in rows]

    @app.post("/api/users", status_code=201)
    def create_user(data: NewUser, user=Depends(current_user)):
        salt = secrets.token_hex(16)
        row = {"id": uid(), "tenant_id": user["tenant_id"], "organization": user["organization"],
               "email": data.email, "salt": salt, "password_hash": password_hash(data.password, salt),
               "role": data.role, "active": 1}
        try:
            with engine.begin() as c:
                c.execute(db.users.insert().values(**row))
                event(c, user, "user_created:" + data.role, row["id"])
        except IntegrityError:
            raise HTTPException(409, "Não foi possível cadastrar este e-mail.")
        return public(row)

    @app.patch("/api/users/{user_id}")
    def change_user(user_id: str, data: UserChange, user=Depends(current_user)):
        if data.role is None and data.active is None:
            raise HTTPException(422, "Informe o perfil ou a situação da conta.")
        with engine.begin() as c:
            target = c.execute(select(db.users).where(db.users.c.id == user_id,
                                                      db.users.c.tenant_id == user["tenant_id"])).mappings().first()
            if not target:
                raise HTTPException(404, "Usuário não encontrado.")
            changes = {}
            if data.role is not None and data.role != target["role"]:
                changes["role"] = data.role
            if data.active is not None and int(data.active) != target["active"]:
                changes["active"] = int(data.active)
            if not changes:
                return public(target)
            remains_admin = changes.get("role", target["role"]) == "admin" and changes.get("active", target["active"])
            if target["role"] == "admin" and target["active"] and not remains_admin:
                admins = c.execute(select(func.count()).select_from(db.users).where(
                    db.users.c.tenant_id == user["tenant_id"], db.users.c.role == "admin",
                    db.users.c.active == 1)).scalar_one()
                if admins <= 1:
                    raise HTTPException(409, "A organização precisa de ao menos um administrador ativo.")
            c.execute(db.users.update().where(db.users.c.id == user_id).values(**changes))
            # Mudança de perfil ou situação vale imediatamente: revoga as sessões da conta.
            c.execute(db.sessions.delete().where(db.sessions.c.user_id == user_id))
            for key, value in changes.items():
                event(c, user, f"user_{key}_changed:{value}", user_id)
            return public(dict(target) | changes)
