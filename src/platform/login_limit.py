"""Limite de tentativas de login (e de confirmação de senha atual).

Conta falhas numa janela deslizante, por conta (e-mail) e por endereço de origem, guardando apenas
SHA-256 de cada um. O bloqueio é verificado antes de conferir a senha, para que tentativas durante o
bloqueio não revelem se a senha estava certa. Um login bem-sucedido zera as falhas da conta.

O endereço é o que o servidor ASGI informa (`request.client.host`). Atrás de proxy, configure o uvicorn
para confiar no proxy (variável FORWARDED_ALLOW_IPS); caso contrário todos os clientes parecem vir do
mesmo endereço e o limite por endereço passa a valer para todos juntos.
"""
import hashlib
import os
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import Column, Integer, String, Table, delete, func, select

from src.platform import storage as db

login_failures = Table('pilot_login_failures', db.metadata,
    Column('id', String, primary_key=True), Column('account_hash', String, nullable=False, index=True),
    Column('address_hash', String, nullable=False, index=True), Column('created_at', Integer, nullable=False, index=True))


def _setting(name, default):
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        raise RuntimeError(f'{name} deve ser um número inteiro.')
    if value < 1:
        raise RuntimeError(f'{name} deve ser maior que zero.')
    return value


class LoginLimiter:
    def __init__(self, engine, clock=time.time):
        self.engine = engine
        self.clock = clock
        self.window = _setting('PLATFORM_LOGIN_WINDOW_SECONDS', 900)
        self.per_account = _setting('PLATFORM_LOGIN_MAX_FAILURES_PER_ACCOUNT', 5)
        self.per_address = _setting('PLATFORM_LOGIN_MAX_FAILURES_PER_ADDRESS', 50)

    @staticmethod
    def _hash(value):
        return hashlib.sha256((value or 'desconhecido').strip().lower().encode()).hexdigest()

    @staticmethod
    def address_of(request):
        return request.client.host if request.client else None

    def check(self, email, address):
        """Levanta 429 com Retry-After se a conta ou o endereço excedeu o limite."""
        now = int(self.clock())
        start = now - self.window
        account, origin = self._hash(email), self._hash(address)
        with self.engine.begin() as c:
            c.execute(delete(login_failures).where(login_failures.c.created_at <= start))
            for column, key, limit in ((login_failures.c.account_hash, account, self.per_account),
                                       (login_failures.c.address_hash, origin, self.per_address)):
                count, oldest = c.execute(select(func.count(), func.min(login_failures.c.created_at))
                                          .where(column == key, login_failures.c.created_at > start)).one()
                if count >= limit:
                    retry = max(1, oldest + self.window - now)
                    raise HTTPException(429, 'Muitas tentativas sem sucesso. Aguarde antes de tentar novamente.',
                                        headers={'Retry-After': str(retry)})

    def failed(self, email, address):
        with self.engine.begin() as c:
            c.execute(login_failures.insert().values(id=str(uuid.uuid4()), account_hash=self._hash(email),
                                                     address_hash=self._hash(address), created_at=int(self.clock())))

    def succeeded(self, email):
        with self.engine.begin() as c:
            c.execute(delete(login_failures).where(login_failures.c.account_hash == self._hash(email)))
