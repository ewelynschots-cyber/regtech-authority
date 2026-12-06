"""PGFN — dívida ativa da União a partir dos dados abertos oficiais.

A PGFN não oferece API aberta de consulta (a API do Serpro exige contrato). Ela publica, por trimestre,
a base completa de inscrições em dívida ativa (SIDA, FGTS e previdenciária) em ZIP com CSV, sob licença
aberta: https://dadosabertos.pgfn.gov.br/AAAA_trimestre_TT/.

O operador importa os arquivos com `scripts/import_pgfn.py`. Só pessoas jurídicas são guardadas
(CPFs vêm mascarados e não servem à consulta por CNPJ). A consulta é local, por CNPJ exato e pela raiz
(8 dígitos: matriz e filiais), e cada resultado fica gravado como evidência com SHA-256.
"""
import csv
import hashlib
import io
import json
import re
import uuid
import zipfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import Depends, HTTPException, Query
from sqlalchemy import Column, Index, Integer, String, Table, Text, func, select, update

from src.platform import storage as db

SYSTEMS = {
    'SIDA': 'Dívida ativa geral (Sistema SIDA)',
    'FGTS': 'Dívida de FGTS',
    'PREVIDENCIARIO': 'Dívida previdenciária (Sistema Dívida)',
}
SOURCE_PAGE = 'https://www.gov.br/pgfn/pt-br/assuntos/divida-ativa-da-uniao/transparencia-fiscal-1/dados-abertos'
LICENSE = 'Dados abertos da PGFN (licença indicada na página oficial)'
MAX_ROWS_PER_LOOKUP = 500
REQUIRED = {'CPF_CNPJ', 'TIPO_PESSOA', 'NOME_DEVEDOR', 'NUMERO_INSCRICAO', 'VALOR_CONSOLIDADO'}
# Ordem fixa: cada inscrição é guardada como lista nesta ordem (metade do espaço de um objeto JSON).
# Só acrescente campos ao final; nunca reordene nem remova. UF_DEVEDOR é o nome usado nos arquivos
# reais (conferido no FGTS 2026-T3); UF_UNIDADE_RESPONSAVEL vem do dicionário de campos publicado.
FIELDS = ('CPF_CNPJ', 'TIPO_PESSOA', 'TIPO_DEVEDOR', 'NOME_DEVEDOR', 'UF_UNIDADE_RESPONSAVEL',
          'UNIDADE_RESPONSAVEL', 'ENTIDADE_RESPONSAVEL', 'UNIDADE_INSCRICAO', 'NUMERO_INSCRICAO',
          'TIPO_SITUACAO_INSCRICAO', 'SITUACAO_INSCRICAO', 'RECEITA_PRINCIPAL', 'DATA_INSCRICAO',
          'INDICADOR_AJUIZADO', 'VALOR_CONSOLIDADO', 'UF_DEVEDOR')

pgfn_imports = Table('pilot_pgfn_imports', db.metadata,
    Column('id', String, primary_key=True), Column('quarter', String, nullable=False),
    Column('system', String, nullable=False, index=True), Column('source_url', String, nullable=False),
    Column('filename', String, nullable=False), Column('sha256', String, nullable=False),
    Column('rows_total', Integer, nullable=False), Column('rows_company', Integer, nullable=False),
    Column('imported_at', String, nullable=False), Column('status', String, nullable=False, index=True))
pgfn_debts = Table('pilot_pgfn_debts', db.metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('import_id', String, nullable=False, index=True), Column('cnpj', String, nullable=False),
    Column('cnpj_root', String, nullable=False), Column('row_json', Text, nullable=False))
# A consulta filtra pela raiz dentro das bases ativas. Com índices separados o SQLite escolhia o de
# import_id (igual em todas as linhas de uma base) e varria a base inteira: ~125 ms no FGTS real.
debts_by_root = Index('ix_pilot_pgfn_debts_root_import', pgfn_debts.c.cnpj_root, pgfn_debts.c.import_id)
pgfn_lookups = Table('pilot_pgfn_lookups', db.metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('status', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def quarter_label(value):
    match = re.fullmatch(r'(\d{4})[-_ ]?(?:T|trimestre_)?0?([1-4])', value.strip(), re.I)
    if not match:
        raise ValueError('Trimestre deve ter o formato AAAA-T1 a AAAA-T4.')
    return f'{match.group(1)}-T{match.group(2)}'


def money(value):
    text = (value or '').strip().replace('R$', '').replace(' ', '')
    if ',' in text:
        text = text.replace('.', '').replace(',', '.')
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ValueError(f'Valor consolidado inválido: {value!r}')
    if not amount.is_finite():
        raise ValueError(f'Valor consolidado inválido: {value!r}')
    return str(amount.quantize(Decimal('0.01')))


def _text_stream(raw):
    head = raw.peek(65536)[:65536] if hasattr(raw, 'peek') else b''
    try:
        head[:-4].decode('utf-8-sig')  # ignora um caractere possivelmente cortado no fim do trecho
        encoding = 'utf-8-sig'
    except UnicodeDecodeError:
        encoding = 'latin-1'
    return io.TextIOWrapper(raw, encoding=encoding, newline='')


def iter_company_rows(text_stream, name):
    header_line = text_stream.readline()
    delimiter = max((';', ',', '|', '\t'), key=header_line.count)
    header = [h.strip().upper() for h in next(csv.reader([header_line], delimiter=delimiter))]
    missing = REQUIRED - set(header)
    if missing:
        raise ValueError(f'{name}: colunas ausentes no layout: {", ".join(sorted(missing))}.')
    total = 0
    for line, values in enumerate(csv.reader(text_stream, delimiter=delimiter), start=2):
        if not values or values == ['']:
            continue
        total += 1
        row = dict(zip(header, (v.strip() for v in values)))
        if 'JUR' not in row['TIPO_PESSOA'].upper():
            yield None
            continue
        digits = re.sub(r'\D', '', row['CPF_CNPJ'])
        if len(digits) != 14:
            yield None
            continue
        try:
            row['VALOR_CONSOLIDADO'] = money(row['VALOR_CONSOLIDADO'])
        except ValueError as exc:
            raise ValueError(f'{name}, linha {line}: {exc}') from None
        yield digits, [row.get(k, '') for k in FIELDS]


def iter_file(path):
    """Gera (cnpj, linha) para pessoas jurídicas e None para as demais, de um ZIP ou CSV."""
    path = Path(path)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if m.filename.lower().endswith('.csv') and not m.is_dir()]
            if not members:
                raise ValueError('O ZIP não contém arquivos CSV.')
            for member in members:
                with archive.open(member) as raw:
                    yield from iter_company_rows(_text_stream(io.BufferedReader(raw)), member.filename)
    else:
        with open(path, 'rb') as raw:
            yield from iter_company_rows(_text_stream(io.BufferedReader(raw)), path.name)


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def import_file(engine, path, *, quarter, system, source_url, batch=5000):
    """Carrega um arquivo oficial; ao terminar, substitui a importação anterior do mesmo sistema."""
    if system not in SYSTEMS:
        raise ValueError('Sistema deve ser SIDA, FGTS ou PREVIDENCIARIO.')
    if not re.fullmatch(r'https://dadosabertos\.pgfn\.gov\.br/[\w./-]+', source_url):
        raise ValueError('Informe a URL oficial do arquivo em https://dadosabertos.pgfn.gov.br/.')
    quarter = quarter_label(quarter)
    record = {'id': str(uuid.uuid4()), 'quarter': quarter, 'system': system, 'source_url': source_url,
              'filename': Path(path).name, 'sha256': file_sha256(path), 'rows_total': 0, 'rows_company': 0,
              'imported_at': datetime.now(timezone.utc).isoformat(), 'status': 'loading'}
    with engine.begin() as c:
        c.execute(pgfn_imports.insert().values(**record))
    try:
        pending = []
        with engine.begin() as c:
            for item in iter_file(path):
                record['rows_total'] += 1
                if item is None:
                    continue
                cnpj, row = item
                record['rows_company'] += 1
                pending.append({'import_id': record['id'], 'cnpj': cnpj, 'cnpj_root': cnpj[:8],
                                'row_json': canonical(row)})
                if len(pending) >= batch:
                    c.execute(pgfn_debts.insert(), pending)
                    pending = []
            if pending:
                c.execute(pgfn_debts.insert(), pending)
            if not record['rows_total']:
                raise ValueError('Arquivo sem linhas de dados.')
            previous = [r for r in c.execute(select(pgfn_imports.c.id).where(
                pgfn_imports.c.system == system, pgfn_imports.c.status == 'active')).scalars()]
            if previous:
                c.execute(pgfn_debts.delete().where(pgfn_debts.c.import_id.in_(previous)))
                c.execute(update(pgfn_imports).where(pgfn_imports.c.id.in_(previous)).values(status='replaced'))
            c.execute(update(pgfn_imports).where(pgfn_imports.c.id == record['id']).values(
                status='active', rows_total=record['rows_total'], rows_company=record['rows_company']))
    except BaseException:
        with engine.begin() as c:
            c.execute(pgfn_debts.delete().where(pgfn_debts.c.import_id == record['id']))
            c.execute(update(pgfn_imports).where(pgfn_imports.c.id == record['id']).values(status='failed'))
        raise
    return record | {'status': 'active'}


def active_imports(c):
    rows = c.execute(select(pgfn_imports).where(pgfn_imports.c.status == 'active')).mappings().all()
    return {r['system']: dict(r) for r in rows}


def lookup(c, cnpj):
    imports = active_imports(c)
    by_import = {i['id']: s for s, i in imports.items()}
    rows = c.execute(select(pgfn_debts.c.import_id, pgfn_debts.c.cnpj, pgfn_debts.c.row_json).where(
        pgfn_debts.c.cnpj_root == cnpj[:8], pgfn_debts.c.import_id.in_(list(by_import) or ['-']))
        .order_by(pgfn_debts.c.cnpj != cnpj, pgfn_debts.c.cnpj, pgfn_debts.c.id)  # CNPJ exato primeiro
        .limit(MAX_ROWS_PER_LOOKUP + 1)).all()
    records = []
    for import_id, found_cnpj, raw in rows[:MAX_ROWS_PER_LOOKUP]:
        row = json.loads(raw)
        if isinstance(row, list):
            row = dict(zip(FIELDS, row))
        row = {k: row.get(k, '') for k in FIELDS}
        records.append({'system': by_import[import_id], 'match': 'cnpj' if found_cnpj == cnpj else 'raiz_cnpj',
                        'cnpj': found_cnpj, 'debtor': row['NOME_DEVEDOR'], 'debtor_type': row['TIPO_DEVEDOR'],
                        'inscription': row['NUMERO_INSCRICAO'], 'situation_type': row['TIPO_SITUACAO_INSCRICAO'],
                        'situation': row['SITUACAO_INSCRICAO'], 'revenue': row['RECEITA_PRINCIPAL'],
                        'inscribed_on': row['DATA_INSCRICAO'], 'judicial': row['INDICADOR_AJUIZADO'],
                        'amount': row['VALOR_CONSOLIDADO'], 'responsible_unit': row['UNIDADE_RESPONSAVEL'],
                        'uf': row['UF_DEVEDOR'] or row['UF_UNIDADE_RESPONSAVEL'],
                        'fgts_entity': row['ENTIDADE_RESPONSAVEL']})
    missing = sorted(set(SYSTEMS) - set(imports))
    if not imports:
        status = 'indisponivel'
    elif records:
        status = 'encontrado'
    elif missing:
        status = 'parcial'
    else:
        status = 'nada_consta'
    totals = {}
    for r in records:
        key = r['situation_type'] or 'Não informado'
        totals[key] = str(Decimal(totals.get(key, '0')) + Decimal(r['amount']))
    limitations = [
        'Base trimestral publicada pela PGFN; inscrições posteriores à extração não aparecem.',
        'Não substitui certidão de regularidade fiscal (CND/CPEN) emitida pela Receita Federal e PGFN.',
        'Inclui créditos em cobrança, garantidos, suspensos por decisão judicial e parcelados: confira a situação de cada inscrição.',
        'A busca pela raiz do CNPJ inclui matriz e filiais; inscrições de corresponsáveis aparecem com o tipo de devedor.',
    ]
    if missing:
        limitations.append('Sistemas sem base carregada: ' + ', '.join(SYSTEMS[s] for s in missing) + '.')
    if len(rows) > MAX_ROWS_PER_LOOKUP:
        limitations.append(f'Mostradas as primeiras {MAX_ROWS_PER_LOOKUP} inscrições; há mais na base.')
    return {'status': status, 'cnpj': cnpj, 'records': records, 'totals_by_situation_type': totals,
            'truncated': len(rows) > MAX_ROWS_PER_LOOKUP,
            'bases': [{'system': s, 'label': SYSTEMS[s], 'quarter': i['quarter'], 'source_url': i['source_url'],
                       'file_sha256': i['sha256'], 'imported_at': i['imported_at'],
                       'rows_company': i['rows_company']} for s, i in sorted(imports.items())],
            'missing_systems': missing, 'source_page': SOURCE_PAGE, 'limitations': limitations}


def register_pgfn_routes(app, engine, current_user, owned, event, uid, now):
    def verified(row):
        if sha256_text(row['input_json']) != row['evidence_sha256']:
            raise HTTPException(409, 'Falha de integridade da consulta PGFN.')
        return {'id': row['id'], 'company_id': row['company_id'], 'created_at': row['created_at'],
                'created_by': row['created_by'], 'status': row['status'],
                'evidence_sha256': row['evidence_sha256'], 'result': json.loads(row['input_json'])}

    @app.get('/api/pgfn/bases')
    def pgfn_bases(user=Depends(current_user)):
        with engine.connect() as c:
            imports = active_imports(c)
        return {'systems': [{'system': s, 'label': label, 'base': imports.get(s) and {
            k: imports[s][k] for k in ('quarter', 'source_url', 'sha256', 'imported_at', 'rows_company')}}
            for s, label in SYSTEMS.items()], 'source_page': SOURCE_PAGE}

    @app.post('/api/companies/{company_id}/pgfn', status_code=201)
    def pgfn_lookup(company_id: str, user=Depends(current_user)):
        with engine.begin() as c:
            company = owned(c, db.companies, company_id, user)
            result = lookup(c, company['cnpj']) | {'checked_at': now()}
            if result['status'] == 'indisponivel':
                raise HTTPException(503, 'A base da PGFN ainda não foi carregada nesta instalação. Nenhuma consulta foi registrada.')
            content = canonical(result)
            row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id, 'created_by': user['id'],
                   'created_at': result['checked_at'], 'status': result['status'], 'input_json': content,
                   'evidence_sha256': sha256_text(content)}
            c.execute(pgfn_lookups.insert().values(**row))
            event(c, user, 'pgfn_lookup', row['id'])
        return verified(row)

    @app.get('/api/companies/{company_id}/pgfn')
    def pgfn_history(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
                     user=Depends(current_user)):
        with engine.connect() as c:
            owned(c, db.companies, company_id, user)
            rows = c.execute(select(pgfn_lookups).where(
                pgfn_lookups.c.tenant_id == user['tenant_id'], pgfn_lookups.c.company_id == company_id)
                .order_by(pgfn_lookups.c.created_at.desc(), pgfn_lookups.c.id).offset(offset).limit(limit)).mappings()
            return [{'id': r['id'], 'created_at': r['created_at'], 'status': r['status'],
                     'evidence_sha256': r['evidence_sha256']} for r in rows]

    @app.get('/api/pgfn/{lookup_id}')
    def pgfn_detail(lookup_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            return verified(owned(c, pgfn_lookups, lookup_id, user))
