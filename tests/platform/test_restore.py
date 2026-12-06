"""Recuperação de ponta a ponta: dados reais da aplicação, cópia, restauração e nova inicialização.

SQLite usa scripts/pilot_backup.py. PostgreSQL usa pg_dump/pg_restore (formato custom) e só roda com
PLATFORM_TEST_POSTGRES_URL e os binários do PostgreSQL no PATH ou em PG_BIN.
"""
import hashlib
import os
import shutil
import subprocess
import uuid
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from scripts.pilot_backup import copy_database
from src.platform.app import create_app

PASSWORD = 'senha-longa-de-teste'
CNPJ = '00000000000191'


async def provider(cnpj):
    return {'cnpj': cnpj, 'razao_social': 'Empresa de teste', 'situacao_cadastral': 2}


def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def populate(url):
    with TestClient(create_app(url, provider=provider)) as client:
        token = client.post('/api/auth/register', json={'email': 'backup@exemplo.test', 'password': PASSWORD,
                                                        'organization': 'Org backup'}).json()['access_token']
        headers = {'Authorization': 'Bearer ' + token}
        client.post('/api/users', headers=headers, json={'email': 'leitor@exemplo.test', 'password': PASSWORD,
                                                         'role': 'viewer'})
        company = client.post('/api/companies', headers=headers, json={'name': 'Empresa', 'cnpj': CNPJ}).json()['id']
        assert client.post(f'/api/companies/{company}/reports', headers=headers).status_code == 201
        document = client.post(f'/api/companies/{company}/documents', params={'filename': 'ato.pdf'},
                               headers=headers, content=pdf()).json()
        dossier = client.post(f'/api/companies/{company}/dossier', headers=headers).json()
        return company, document['id'], dossier


def verify_restored(url, company, document_id, dossier):
    with TestClient(create_app(url, provider=provider)) as client:
        token = client.post('/api/auth/login', json={'email': 'backup@exemplo.test', 'password': PASSWORD})
        assert token.status_code == 200, token.text
        headers = {'Authorization': 'Bearer ' + token.json()['access_token']}
        assert [u['role'] for u in client.get('/api/users', headers=headers).json()] == ['admin', 'viewer']
        download = client.get(f'/api/documents/{document_id}/download', headers=headers)
        assert hashlib.sha256(download.content).hexdigest() == hashlib.sha256(pdf()).hexdigest()
        # O dossiê gravado antes da cópia reabre com o mesmo hash; um novo confere todos os registros.
        assert client.get(f'/api/dossiers/{dossier["dossier"]["id"]}', headers=headers).json() == dossier
        fresh = client.post(f'/api/companies/{company}/dossier', headers=headers).json()['dossier']
        assert fresh['integrity']['status'] == 'ok'
        before = {k: [i['sha256'] for i in s['items']] for k, s in dossier['dossier']['sections'].items()}
        after = {k: [i['sha256'] for i in s['items']] for k, s in fresh['sections'].items()}
        assert before == after


def test_sqlite_backup_restore_and_restart(tmp_path):
    source = tmp_path / 'platform.db'
    company, document_id, dossier = populate('sqlite:///' + str(source))
    backup = copy_database(source, tmp_path / 'backup.db')
    restored = copy_database(backup, tmp_path / 'restored.db')
    source.unlink()  # perda do banco original
    verify_restored('sqlite:///' + str(restored), company, document_id, dossier)


def _pg_tool(name):
    folder = os.getenv('PG_BIN')
    return shutil.which(os.path.join(folder, name) if folder else name)


@pytest.mark.skipif(not os.getenv('PLATFORM_TEST_POSTGRES_URL') or not _pg_tool('pg_dump'),
                    reason='PostgreSQL de teste não configurado')
def test_postgres_dump_restore_and_restart(tmp_path):
    base = make_url(os.environ['PLATFORM_TEST_POSTGRES_URL'])
    admin = create_engine(base, isolation_level='AUTOCOMMIT')
    names = ['origem_' + uuid.uuid4().hex[:12], 'restaurado_' + uuid.uuid4().hex[:12]]
    with admin.connect() as c:
        for name in names:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    source, target = (base.set(database=n).render_as_string(hide_password=False) for n in names)
    company, document_id, dossier = populate(source)
    dump = tmp_path / 'platform.dump'
    libpq = lambda url: make_url(url).set(drivername='postgresql').render_as_string(hide_password=False)
    subprocess.run([_pg_tool('pg_dump'), '--format=custom', '--no-owner', '--file', str(dump), '--dbname',
                    libpq(source)], check=True, env=os.environ | {'LC_ALL': 'C'})
    subprocess.run([_pg_tool('pg_restore'), '--no-owner', '--exit-on-error', '--dbname', libpq(target), str(dump)],
                   check=True, env=os.environ | {'LC_ALL': 'C'})
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{names[0]}" WITH (FORCE)'))  # perda do banco original
    verify_restored(target, company, document_id, dossier)
