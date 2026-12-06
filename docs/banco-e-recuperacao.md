# Banco de dados, migrações e recuperação

## Banco
`PLATFORM_DATABASE_URL` define o banco. São suportados:
- **SQLite** (padrão do `docker-compose.hostinger.yml`: `sqlite:////data/platform.db` no volume `platform_data`).
- **PostgreSQL**: `postgresql://usuario:senha@host:5432/banco` (`postgres://` também é aceito). Driver `psycopg2-binary`, já em `requirements.txt`. Conexões são testadas antes do uso (`pool_pre_ping`).

Em 06/12/2026 a suíte inteira da plataforma integrada passou nos dois bancos (PostgreSQL 15 local, temporário).

## Migrações
Na inicialização, `src/platform/migrations.py` aplica as revisões pendentes, em ordem, uma única vez. A tabela `pilot_schema_version` registra o número e a data de cada revisão aplicada. Duas instâncias iniciando juntas não migram em paralelo: há trava (`BEGIN IMMEDIATE` no SQLite, advisory lock no PostgreSQL). Se o banco tiver revisões desconhecidas, por exemplo depois de voltar para uma versão anterior do código, a aplicação recusa iniciar.

| Revisão | Conteúdo |
| --- | --- |
| 1 | Esquema completo da plataforma (cria só o que não existe; nada é apagado) |
| 2 | Perfis: `role` e `active` em `pilot_users`; contas anteriores viram administradoras |

Para mudar o esquema, acrescente uma função ao fim de `REVISIONS`. Nunca edite nem reordene as anteriores. Faça backup antes de publicar uma versão com revisão nova.

## Backup e restauração

### SQLite
```sh
python scripts/pilot_backup.py backup /data/platform.db /backup/platform-AAAAMMDD.db
python scripts/pilot_backup.py restore /backup/platform-AAAAMMDD.db /data/platform-restaurado.db
```
A cópia usa a API de backup do SQLite e funciona com a aplicação no ar. Ela confere `PRAGMA integrity_check`, grava com permissão 600 e nunca sobrescreve arquivo existente. Para restaurar: pare a aplicação, aponte `PLATFORM_DATABASE_URL` para o arquivo restaurado e inicie de novo.

### PostgreSQL
```sh
pg_dump --format=custom --no-owner --file platform-AAAAMMDD.dump "$PLATFORM_DATABASE_URL"
createdb banco_restaurado
pg_restore --no-owner --exit-on-error --dbname "postgresql://.../banco_restaurado" platform-AAAAMMDD.dump
```
Restaure sempre num banco novo e aponte a aplicação para ele depois de conferir.

### O que o teste de recuperação confere
`tests/platform/test_restore.py`, nos dois bancos:
1. Cria uma organização com administrador e leitor, uma empresa, uma consulta cadastral, um PDF e um dossiê.
2. Faz o backup, restaura num banco novo e apaga o original.
3. Inicia a aplicação no banco restaurado e confere: login, perfis, bytes do PDF (SHA-256), o dossiê gravado reabrindo com o mesmo hash e um novo dossiê com integridade "ok" e os mesmos hashes de registro.

**Não verificado:** restauração no servidor de produção, retenção e cópia externa dos backups e tempo de recuperação. Estas etapas ficam no procedimento de implantação (`docs/hostinger.md`, item 4).

## Testes em PostgreSQL
```sh
PLATFORM_TEST_POSTGRES_URL=postgresql://usuario@host/postgres PG_BIN=/caminho/do/postgres/bin pytest -q tests/platform tests/test_aml.py
```
Cada aplicação de teste recebe um banco novo. O usuário precisa poder criar bancos. Use um servidor descartável, nunca o de produção.
