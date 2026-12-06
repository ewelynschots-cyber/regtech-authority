"""Fontes oficiais do critério 4: PGFN (dados abertos importados) e consulta assistida das demais."""
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import select, update

from src.platform import pgfn
from src.platform.app import create_app
from src.platform.source_checks import source_checks

ROOT = Path(__file__).resolve().parents[2]
CNPJ = '00000000000191'            # matriz (fictícia para o teste)
BRANCH = '00000000000272'          # mesma raiz, outra filial
OTHER = '27977293000118'
HEADER = ('CPF_CNPJ;TIPO_PESSOA;TIPO_DEVEDOR;NOME_DEVEDOR;UF_UNIDADE_RESPONSAVEL;UNIDADE_RESPONSAVEL;'
          'NUMERO_INSCRICAO;TIPO_SITUACAO_INSCRICAO;SITUACAO_INSCRICAO;RECEITA_PRINCIPAL;DATA_INSCRICAO;'
          'INDICADOR_AJUIZADO;VALOR_CONSOLIDADO')
URL = 'https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_Sistema_SIDA.zip'


def row(doc, kind='Pessoa jurídica', name='EMPRESA FICTÍCIA LTDA', number='8020600000001', value='1.234,56',
        situation='Em cobrança'):
    return (f'{doc};{kind};PRINCIPAL;{name};SP;PRFN 3ª Região;{number};{situation};ATIVA EM COBRANCA;'
            f'IRPJ;15/03/2024;SIM;{value}')


def zip_file(path, *csv_texts, encoding='latin-1'):
    with zipfile.ZipFile(path, 'w') as archive:
        for i, text in enumerate(csv_texts):
            archive.writestr(f'arquivo_lai_SIDA_{i}_202609.csv', text.encode(encoding))
    return path


def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def env():
    app = create_app('sqlite://')
    with TestClient(app) as client:
        r = client.post('/api/auth/register', json={'email': 'fontes@exemplo.test', 'password': 'senha-longa-de-teste',
                                                    'organization': 'Org fontes'})
        headers = {'Authorization': 'Bearer ' + r.json()['access_token']}
        company = client.post('/api/companies', headers=headers, json={'name': 'Empresa', 'cnpj': CNPJ}).json()['id']
        yield app, client, headers, company


def load_sida(app, tmp_path, quarter='2026-T3', extra=()):
    path = zip_file(tmp_path / f'sida-{quarter}.zip',
                    '\n'.join([HEADER, row(CNPJ), row(BRANCH, number='8020600000002', value='100,00',
                                                       situation='Benefício fiscal'),
                               row('***.123.456-**', kind='Pessoa física', name='PESSOA FÍSICA'), *extra]) + '\n',
                    '\n'.join([HEADER, row(OTHER, name='OUTRA EMPRESA', number='8020600000003')]) + '\n')
    return pgfn.import_file(app.state.engine, path, quarter=quarter, system='SIDA', source_url=URL)


def test_lookup_before_any_base_is_refused_and_not_recorded(env):
    app, client, headers, company = env
    r = client.post(f'/api/companies/{company}/pgfn', headers=headers)
    assert r.status_code == 503 and 'não foi carregada' in r.json()['detail']
    assert client.get(f'/api/companies/{company}/pgfn', headers=headers).json() == []
    dossier = client.post(f'/api/companies/{company}/dossier', headers=headers).json()['dossier']
    assert {s['key']: s['status'] for s in dossier['sources']}['pgfn'] == 'indisponivel'


def test_import_and_lookup_by_cnpj_and_root(env, tmp_path):
    app, client, headers, company = env
    result = load_sida(app, tmp_path)
    assert result['rows_total'] == 4 and result['rows_company'] == 3  # pessoa física não é guardada
    bases = client.get('/api/pgfn/bases', headers=headers).json()['systems']
    assert [b['base'] and b['base']['quarter'] for b in bases] == ['2026-T3', None, None]

    r = client.post(f'/api/companies/{company}/pgfn', headers=headers)
    assert r.status_code == 201, r.text
    lookup = r.json()
    data = lookup['result']
    assert lookup['status'] == data['status'] == 'encontrado'
    assert [(x['cnpj'], x['match'], x['amount']) for x in data['records']] == [
        (CNPJ, 'cnpj', '1234.56'), (BRANCH, 'raiz_cnpj', '100.00')]
    assert data['records'][0]['debtor'] == 'EMPRESA FICTÍCIA LTDA'  # Latin-1 decodificado
    assert data['totals_by_situation_type'] == {'Em cobrança': '1234.56', 'Benefício fiscal': '100.00'}
    assert data['bases'][0]['file_sha256'] == hashlib.sha256((tmp_path / 'sida-2026-T3.zip').read_bytes()).hexdigest()
    assert data['missing_systems'] == ['FGTS', 'PREVIDENCIARIO']
    assert any('certidão' in x for x in data['limitations'])

    stored = client.get(f'/api/pgfn/{lookup["id"]}', headers=headers).json()
    assert stored == lookup
    dossier = client.post(f'/api/companies/{company}/dossier', headers=headers).json()['dossier']
    source = {s['key']: s for s in dossier['sources']}['pgfn']
    assert source['status'] == 'encontrado' and 'SIDA 2026-T3' in source['note']
    assert dossier['sections']['pgfn']['items'][0]['integrity'] == 'ok'
    assert len(dossier['sections']['pgfn']['items'][0]['findings']) == 2

    with app.state.engine.begin() as c:
        c.execute(update(pgfn.pgfn_lookups).values(input_json='{"adulterado":1}'))
    assert client.get(f'/api/pgfn/{lookup["id"]}', headers=headers).status_code == 409


def test_partial_then_nothing_found_with_all_systems(env, tmp_path):
    app, client, headers, company = env
    other = client.post('/api/companies', headers=headers, json={'name': 'Sem dívida', 'cnpj': '11222333000181'}).json()['id']
    load_sida(app, tmp_path)
    assert client.post(f'/api/companies/{other}/pgfn', headers=headers).json()['status'] == 'parcial'
    for system in ('FGTS', 'PREVIDENCIARIO'):
        path = tmp_path / f'{system}.csv'
        path.write_text(HEADER + '\n' + row(OTHER) + '\n', encoding='utf-8')
        pgfn.import_file(app.state.engine, path, quarter='2026-T3', system=system,
                         source_url=f'https://dadosabertos.pgfn.gov.br/2026_trimestre_03/{system}.zip')
    result = client.post(f'/api/companies/{other}/pgfn', headers=headers).json()
    assert result['status'] == 'nada_consta' and result['result']['records'] == []


def test_new_quarter_replaces_previous_and_failed_import_keeps_it(env, tmp_path):
    app, client, headers, company = env
    load_sida(app, tmp_path)
    load_sida(app, tmp_path, quarter='2026-T4', extra=[row(CNPJ, number='8020600000009', value='5,00')])
    data = client.post(f'/api/companies/{company}/pgfn', headers=headers).json()['result']
    assert data['bases'][0]['quarter'] == '2026-T4' and len(data['records']) == 3
    with app.state.engine.connect() as c:
        statuses = c.execute(select(pgfn.pgfn_imports.c.quarter, pgfn.pgfn_imports.c.status)
                             .order_by(pgfn.pgfn_imports.c.quarter)).all()
        assert [tuple(s) for s in statuses] == [('2026-T3', 'replaced'), ('2026-T4', 'active')]

    bad = zip_file(tmp_path / 'ruim.zip', 'CPF_CNPJ;NOME\n123;X\n')
    with pytest.raises(ValueError, match='colunas ausentes'):
        pgfn.import_file(app.state.engine, bad, quarter='2027-T1', system='SIDA', source_url=URL)
    broken = zip_file(tmp_path / 'valor.zip', HEADER + '\n' + row(CNPJ, value='abc') + '\n')
    with pytest.raises(ValueError, match='Valor consolidado'):
        pgfn.import_file(app.state.engine, broken, quarter='2027-T1', system='SIDA', source_url=URL)
    data = client.post(f'/api/companies/{company}/pgfn', headers=headers).json()['result']
    assert data['bases'][0]['quarter'] == '2026-T4' and len(data['records']) == 3
    with pytest.raises(ValueError, match='URL oficial'):
        pgfn.import_file(app.state.engine, bad, quarter='2027-T1', system='SIDA', source_url='https://exemplo.test/x.zip')
    with pytest.raises(ValueError, match='Trimestre'):
        pgfn.import_file(app.state.engine, bad, quarter='2027-T5', system='SIDA', source_url=URL)


def test_import_script(tmp_path):
    database = tmp_path / 'platform.db'
    path = zip_file(tmp_path / 'sida.zip', HEADER + '\n' + row(CNPJ) + '\n')
    command = [sys.executable, 'scripts/import_pgfn.py', '--quarter', '2026-T3', '--system', 'SIDA',
               '--source-url', URL, str(path)]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          env=os.environ | {'PLATFORM_DATABASE_URL': 'sqlite:///' + str(database)})
    assert done.returncode == 0, done.stderr
    assert '1 inscrições de pessoas jurídicas' in done.stdout
    failed = subprocess.run(command[:-1] + [str(tmp_path / 'inexistente.zip')], cwd=ROOT, capture_output=True,
                            text=True, env=os.environ | {'PLATFORM_DATABASE_URL': 'sqlite:///' + str(database)})
    assert failed.returncode == 1 and 'Importação não concluída' in failed.stderr


def test_other_organization_cannot_read_lookup(env, tmp_path):
    app, client, headers, company = env
    load_sida(app, tmp_path)
    lookup = client.post(f'/api/companies/{company}/pgfn', headers=headers).json()
    r = client.post('/api/auth/register', json={'email': 'b@exemplo.test', 'password': 'senha-longa-de-teste',
                                                'organization': 'Org B'})
    other = {'Authorization': 'Bearer ' + r.json()['access_token']}
    assert client.get(f'/api/pgfn/{lookup["id"]}', headers=other).status_code == 404
    assert client.get(f'/api/companies/{company}/pgfn', headers=other).status_code == 404
    assert client.post(f'/api/companies/{company}/pgfn', headers=other).status_code == 404


def check(**changes):
    return {'source': 'censec', 'result': 'nada_consta', 'consulted_at': '2026-12-06T10:00:00-03:00',
            'query': 'CNPJ 00.000.000/0001-91 no CESDI', 'summary': 'Pesquisa por CNPJ no CESDI sem atos localizados.',
            'reference': 'Tela de resultado salva em PDF'} | changes


def test_assisted_check_requires_evidence_and_feeds_dossier(env):
    app, client, headers, company = env
    catalog = client.get('/api/source-checks/sources', headers=headers).json()
    assert [s['key'] for s in catalog['sources']] == ['mediador', 'cjpg', 'jusbr', 'censec']
    path = f'/api/companies/{company}/source-checks'
    assert client.post(path, headers=headers, json=check()).status_code == 422  # sem comprovante
    assert client.post(path, headers=headers, json=check(consulted_at='2026-12-06T10:00:00')).status_code == 422
    assert client.post(path, headers=headers, json=check(consulted_at='2099-01-01T10:00:00+00:00',
                                                          result='indisponivel')).status_code == 422
    assert client.post(path, headers=headers, json=check(source='outra')).status_code == 422

    other_company = client.post('/api/companies', headers=headers, json={'name': 'Outra', 'cnpj': OTHER}).json()['id']
    foreign_doc = client.post(f'/api/companies/{other_company}/documents', params={'filename': 'c.pdf'},
                              headers=headers, content=pdf()).json()['id']
    assert client.post(path, headers=headers, json=check(document_id=foreign_doc)).status_code == 422

    doc = client.post(f'/api/companies/{company}/documents', params={'filename': 'censec.pdf'},
                      headers=headers, content=pdf()).json()
    created = client.post(path, headers=headers, json=check(document_id=doc['id']))
    assert created.status_code == 201, created.text
    body = created.json()
    assert body['method'] == 'consulta_assistida' and body['document']['sha256'] == doc['sha256']
    unavailable = client.post(path, headers=headers, json=check(source='jusbr', result='indisponivel',
                                                                query='Consulta por CNPJ no jus.br',
                                                                summary='Portal exige login gov.br da parte; sem acesso.'))
    assert unavailable.status_code == 201

    dossier = client.post(f'/api/companies/{company}/dossier', headers=headers).json()['dossier']
    sources = {s['key']: s for s in dossier['sources']}
    assert sources['censec']['status'] == 'nada_consta'
    assert sources['censec']['evidence_document_sha256'] == doc['sha256']
    assert sources['jusbr']['status'] == 'indisponivel'
    assert sources['mediador']['status'] == 'requer_acesso_autorizado'
    assert dossier['sections']['source_checks']['count'] == 2

    with app.state.engine.begin() as c:
        c.execute(update(source_checks).where(source_checks.c.id == body['id']).values(input_json='{}'))
    assert client.get(f'/api/source-checks/{body["id"]}', headers=headers).status_code == 409
    dossier = client.post(f'/api/companies/{company}/dossier', headers=headers).json()['dossier']
    assert {'section': 'source_checks', 'id': body['id']} in dossier['integrity']['failures']


def test_assisted_check_isolation(env):
    app, client, headers, company = env
    created = client.post(f'/api/companies/{company}/source-checks', headers=headers,
                          json=check(result='indisponivel')).json()
    r = client.post('/api/auth/register', json={'email': 'c@exemplo.test', 'password': 'senha-longa-de-teste',
                                                'organization': 'Org C'})
    other = {'Authorization': 'Bearer ' + r.json()['access_token']}
    assert client.get(f'/api/source-checks/{created["id"]}', headers=other).status_code == 404
    assert client.get(f'/api/companies/{company}/source-checks', headers=other).status_code == 404
    assert client.post(f'/api/companies/{company}/source-checks', headers=other,
                       json=check(result='indisponivel')).status_code == 404


# Layout real conferido no arquivo FGTS 2026-T3 (21/10/2026): ';', Latin-1, UF_DEVEDOR, valor com ponto decimal.
REAL_HEADER = ('CPF_CNPJ;TIPO_PESSOA;TIPO_DEVEDOR;NOME_DEVEDOR;UF_DEVEDOR;UNIDADE_RESPONSAVEL;ENTIDADE_RESPONSAVEL;'
               'UNIDADE_INSCRICAO;NUMERO_INSCRICAO;TIPO_SITUACAO_INSCRICAO;SITUACAO_INSCRICAO;RECEITA_PRINCIPAL;'
               'DATA_INSCRICAO;INDICADOR_AJUIZADO;VALOR_CONSOLIDADO')


def real_row(doc, number, value):
    return (f'{doc};Pessoa jurídica;Principal;EMPRESA FICTÍCIA LTDA;BA;BAHIA;PGFN;BAHIA;{number};Em cobrança;'
            f'ENC PROTESTO;Contribuições FGTS;27/02/2023;NAO;{value}')


def test_real_fgts_layout_is_read_correctly(env, tmp_path):
    app, client, headers, company = env
    branch = '00000000000353'
    text = '\n'.join([REAL_HEADER, real_row(branch, 'FGBA202300001', '57555.30'),
                      real_row('00.000.000/0001-91', 'FGBA202300002', '1062.91')]) + '\n'
    path = tmp_path / 'Dados_abertos_FGTS.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('arquivo_lai_FGTS_1_202609.csv', text.encode('latin-1'))
    pgfn.import_file(app.state.engine, path, quarter='2026-T3', system='FGTS',
                     source_url='https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_FGTS.zip')
    with app.state.engine.connect() as c:
        stored = c.execute(pgfn.pgfn_debts.select()).mappings().first()['row_json']
    assert json.loads(stored)[0]  # guardado em lista compacta, na ordem de FIELDS
    result = client.post(f'/api/companies/{company}/pgfn', headers=headers).json()['result']
    first, second = result['records']
    assert first['cnpj'] == CNPJ and first['match'] == 'cnpj'  # CNPJ exato antes das filiais
    assert second['cnpj'] == branch and second['match'] == 'raiz_cnpj'
    assert first['uf'] == 'BA' and first['debtor'] == 'EMPRESA FICTÍCIA LTDA' and first['fgts_entity'] == 'PGFN'
    assert first['amount'] == '1062.91' and second['amount'] == '57555.30'
    assert result['totals_by_situation_type'] == {'Em cobrança': '58618.21'}
