"""
Configuração do pytest para a plataforma KYC
Este arquivo é automaticamente carregado pelo pytest
"""

import sys
import os

# Adicionar o diretório raiz ao PYTHONPATH
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Opcional: PLATFORM_TEST_POSTGRES_URL=postgresql://... roda os testes da plataforma integrada em
# PostgreSQL. Cada aplicação de teste que pediria SQLite em memória recebe um banco novo e vazio.
_POSTGRES = os.getenv("PLATFORM_TEST_POSTGRES_URL")
if _POSTGRES:
    import uuid
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from src.platform import storage as _storage

    _admin = create_engine(_POSTGRES, isolation_level="AUTOCOMMIT")
    _make_engine = _storage.make_engine

    def _fresh_postgres(url):
        if url in ("sqlite://", "sqlite:///:memory:"):
            name = "teste_" + uuid.uuid4().hex[:16]
            with _admin.connect() as connection:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
            url = make_url(_POSTGRES).set(database=name).render_as_string(hide_password=False)
        return _make_engine(url)

    _storage.make_engine = _fresh_postgres
