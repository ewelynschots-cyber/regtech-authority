"""Segundo fator obrigatório na aplicação integrada."""
import hashlib
import hmac
import os
import secrets
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.platform.domain import Credentials
from src.platform.storage import factors, sessions


class Login(Credentials):
    code: str = Field(default="", max_length=64)
    ticket: str = Field(default="", max_length=128)


def cipher_from_env():
    key = os.getenv("PLATFORM_MFA_KEY")
    if not key:
        raise RuntimeError("Configure PLATFORM_MFA_KEY no cofre de segredos antes de iniciar.")
    return Fernet(key.encode())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def challenge(c, cipher, user, record, now, event):
    uid = user['id']
    ticket = secrets.token_urlsafe(32)
    secret = pyotp.random_base32()
    values = dict(secret=cipher.encrypt((uid + ':' + secret).encode()).decode(),
                  ticket=digest(ticket), expires=now + 300, last_step=-1, recovery=record.recovery if record else None)
    if record:
        result = c.execute(factors.update().where(
            factors.c.user_id == uid, factors.c.secret == record.secret,
            factors.c.recovery == record.recovery).values(**values))
        if result.rowcount != 1:
            raise HTTPException(409, 'Tente novamente.')
    else:
        try:
            c.execute(factors.insert().values(user_id=uid, **values))
        except IntegrityError:
            raise HTTPException(409, 'Reinicie a configuração.')
    c.execute(sessions.delete().where(sessions.c.user_id == uid))
    event(c, user, 'mfa_setup_started', uid)
    return dict(mfa='setup', secret=secret, ticket=ticket)


def verify(c, cipher, user, data, event):
    """None libera sessão. Um dicionário exige nova etapa. False indica falha."""
    uid = user['id']
    now = int(time.time())
    row = c.execute(select(factors).where(factors.c.user_id == uid)).first()
    if not row or row.recovery is None:
        if not data.ticket:
            return challenge(c, cipher, user, row, now, event)
        if not row or row.expires <= now or not hmac.compare_digest(row.ticket, digest(data.ticket)):
            return False
    elif data.ticket:
        if not row.ticket or row.expires <= now or not hmac.compare_digest(row.ticket, digest(data.ticket)):
            return False
    elif not data.code:
        return {'mfa': 'verify'}
    elif hmac.compare_digest(row.recovery, digest(data.code)):
        event(c, user, 'mfa_recovered', uid)
        return challenge(c, cipher, user, row, now, event)
    elif row.ticket:
        return False

    try:
        owner, secret = cipher.decrypt(row.secret.encode()).decode().split(':', 1)
    except InvalidToken:
        raise HTTPException(503, 'Autenticador indisponível. Contate o administrador.')
    if owner != uid or len(data.code) != 6 or not data.code.isascii() or not data.code.isdigit():
        return False
    totp = pyotp.TOTP(secret)
    step = now // 30
    accepted = next((i for i in (step, step - 1, step + 1)
                     if i > row.last_step and hmac.compare_digest(totp.at(i * 30), data.code)), None)
    if accepted is None:
        return False
    update = factors.update().where(factors.c.user_id == uid, factors.c.secret == row.secret,
                                    factors.c.last_step == row.last_step)
    if row.ticket:
        recovery = secrets.token_hex(16)
        result = c.execute(update.values(last_step=accepted, recovery=digest(recovery), ticket='', expires=0))
        if result.rowcount != 1:
            return False
        event(c, user, 'mfa_enabled', uid)
        return {'recovery_code': recovery}
    if c.execute(update.values(last_step=accepted)).rowcount != 1:
        return False
    return None
