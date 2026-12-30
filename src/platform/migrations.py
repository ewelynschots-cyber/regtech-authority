"""Revisões ordenadas do banco da plataforma integrada (SQLite e PostgreSQL).

Cada revisão roda uma única vez, em ordem, dentro de uma transação com trava (BEGIN IMMEDIATE no
SQLite, advisory lock no PostgreSQL), para que duas instâncias iniciando juntas não migrem em paralelo.
Revisões nunca apagam dados e devem ser idempotentes: um banco novo recebe o esquema atual completo
na revisão 1 e as seguintes apenas confirmam o que já existe.

Para mudar o esquema: acrescente uma função ao fim de REVISIONS. Nunca edite nem reordene as anteriores.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, Integer, MetaData, String, Table, inspect, select, text

from src.platform import storage as db
# Tabelas definidas fora de storage.py precisam estar no metadata antes da revisão 1.
from src.platform import dossier, login_limit, patrimonial, pgfn, source_checks  # noqa: F401

versions = Table("pilot_schema_version", MetaData(),
                 Column("revision", Integer, primary_key=True), Column("applied_at", String, nullable=False))
LOCK_ID = 734122911


def baseline(connection):
    db.metadata.create_all(connection)


def user_roles(connection):
    """Perfis: bancos anteriores ganham `role` e `active`; contas existentes viram administradoras."""
    existing = {column["name"] for column in inspect(connection).get_columns(db.users.name)}
    for name, ddl in (("role", "VARCHAR NOT NULL DEFAULT 'admin'"), ("active", "INTEGER NOT NULL DEFAULT 1")):
        if name not in existing:
            connection.execute(text(f"ALTER TABLE {db.users.name} ADD COLUMN {name} {ddl}"))


def official_sources(connection):
    """PGFN (dados abertos importados e consultas) e consultas assistidas das demais fontes oficiais."""
    for table in (pgfn.pgfn_imports, pgfn.pgfn_debts, pgfn.pgfn_lookups, source_checks.source_checks):
        table.create(connection, checkfirst=True)


def patrimonial_intelligence(connection):
    """Investigações patrimoniais e o histórico de revisão dos seus alertas."""
    for table in (patrimonial.investigations, patrimonial.alert_reviews):
        table.create(connection, checkfirst=True)


def pgfn_root_index(connection):
    """Índice composto (raiz do CNPJ, base) para a consulta à PGFN em bases do tamanho real."""
    pgfn.debts_by_root.create(connection, checkfirst=True)


def mfa_revision(connection):
    db.factors.create(connection, checkfirst=True)
    connection.execute(db.sessions.delete())


REVISIONS = (baseline, user_roles, official_sources, patrimonial_intelligence, pgfn_root_index, mfa_revision)


def migrate(engine):
    with engine.begin() as connection:
        dialect = connection.dialect.name
        if dialect == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        elif dialect == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})
        else:
            raise RuntimeError("Banco incompatível com as migrações da plataforma (use SQLite ou PostgreSQL).")
        versions.create(connection, checkfirst=True)
        applied = list(connection.scalars(select(versions.c.revision).order_by(versions.c.revision)))
        if applied != list(range(1, len(applied) + 1)) or len(applied) > len(REVISIONS):
            raise RuntimeError("Histórico de migrações incompatível com esta versão da plataforma.")
        for revision, step in enumerate(REVISIONS[len(applied):], start=len(applied) + 1):
            step(connection)
            connection.execute(versions.insert().values(
                revision=revision, applied_at=datetime.now(timezone.utc).isoformat()))
        return len(REVISIONS)

