"""Inteligência patrimonial: rede de vínculos e cronologia declaradas, com fonte para cada item.

Portado do aplicativo Flask (branches feature/inteligencia-patrimonial e feature/dossie-fiscal-patrimonial).
Escopo do congelamento: "revisão e integração controlada, sem atribuir acesso ao SNIPER".

- Nada é consultado automaticamente. Pessoas, empresas, bens, processos, créditos, vínculos e eventos
  são informados pelo analista e cada um aponta para ao menos uma fonte identificada.
- Uma fonte pode apontar para um PDF já enviado em Documentos da empresa; nesse caso o SHA-256 do
  comprovante entra na evidência e a fonte passa de "declarada" a "documento anexado".
- Finalidade e fundamento jurídico são obrigatórios (LGPD, art. 6º, I e II, e art. 7º).
- O único alerta automático é a transferência de bem posterior a uma autuação fiscal da mesma
  entidade. Alertas não comprovam fraude: cada um recebe revisão humana com histórico encadeado por SHA-256.
"""
import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Column, Integer, String, Table, Text, UniqueConstraint, select
from sqlalchemy.exc import IntegrityError

from src.platform import storage as db

KINDS = {'person': 'Pessoa', 'company': 'Empresa', 'asset': 'Bem', 'process': 'Processo', 'credit': 'Crédito'}
RELATIONS = {'partner': 'Sócio', 'administrator': 'Administrador', 'beneficial_owner': 'Beneficiário final',
             'owns': 'Titular de', 'linked_to': 'Vinculado a', 'creditor': 'Credor', 'debtor': 'Devedor',
             'party': 'Parte em'}
PURPOSES = {'due_diligence': 'Diligência', 'kyc_kyb': 'KYC/KYB', 'asset_recovery': 'Recuperação de ativos',
            'judicial_enforcement': 'Execução judicial', 'credit_analysis': 'Análise de crédito',
            'fiscal_diligence': 'Diligência fiscal'}
EVENT_KINDS = {'tax_assessment': 'Autuação fiscal', 'asset_transfer': 'Transferência de bem',
               'corporate_change': 'Alteração societária', 'other': 'Outro'}
REVIEW_STATUS = {'pending': 'Pendente', 'in_review': 'Em análise', 'explained': 'Esclarecido',
                 'confirmed': 'Confirmado para aprofundamento'}
LIMITATIONS = [
    'Entidades, vínculos e eventos foram declarados pelo analista; só as fontes com documento anexado têm comprovante na plataforma.',
    'Sem acesso ao SNIPER/CNJ, a bloqueios judiciais ou a bases sigilosas.',
    'Vínculos não comprovam fraude, propriedade efetiva ou disponibilidade de bens.',
    'O alerta compara apenas datas declaradas para a mesma entidade; datas no mesmo dia não geram alerta.',
]
ID = r'^[A-Za-z0-9_-]{1,64}$'
SourceIds = list[str]

investigations = Table('pilot_patrimonial_investigations', db.metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('name', String, nullable=False),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('assessment_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False))

alert_reviews = Table('pilot_patrimonial_reviews', db.metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('investigation_id', String, nullable=False, index=True), Column('alert_index', Integer, nullable=False),
    Column('revision', Integer, nullable=False), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('content_json', Text, nullable=False),
    Column('previous_sha256', String, nullable=False), Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('investigation_id', 'alert_index', 'revision', name='uq_patrimonial_review_revision'))


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', populate_by_name=True)


class Source(Strict):
    id: str = Field(pattern=ID)
    reference: str = Field(min_length=1, max_length=500)
    accessed_at: datetime
    document_id: str | None = Field(default=None, max_length=64)

    @field_validator('accessed_at')
    @classmethod
    def with_timezone(cls, value):
        if value.utcoffset() is None:
            raise ValueError('Data de consulta deve conter horário e fuso (ISO 8601).')
        return value


class Node(Strict):
    cnpj: str | None = Field(default=None, max_length=18)

    @field_validator('cnpj')
    @classmethod
    def valid_cnpj(cls, value):
        from src.platform.domain import normalize_cnpj
        return normalize_cnpj(value) if value is not None else None

    id: str = Field(pattern=ID)
    kind: Literal['person', 'company', 'asset', 'process', 'credit']
    label: str = Field(min_length=1, max_length=200)
    source_ids: SourceIds = Field(min_length=1, max_length=50)


class Edge(Strict):
    from_: str = Field(alias='from', pattern=ID)
    to: str = Field(pattern=ID)
    relation: Literal['partner', 'administrator', 'beneficial_owner', 'owns', 'linked_to', 'creditor', 'debtor', 'party']
    source_ids: SourceIds = Field(min_length=1, max_length=50)


class Event(Strict):
    date: date
    kind: Literal['tax_assessment', 'asset_transfer', 'corporate_change', 'other']
    entity_id: str = Field(pattern=ID)
    description: str = Field(min_length=1, max_length=500)
    source_ids: SourceIds = Field(min_length=1, max_length=50)


class InvestigationInput(Strict):
    name: str = Field(min_length=1, max_length=160)
    purpose: Literal['due_diligence', 'kyc_kyb', 'asset_recovery', 'judicial_enforcement', 'credit_analysis',
                     'fiscal_diligence']
    legal_basis: str = Field(min_length=5, max_length=500)
    case_reference: str = Field(default='', max_length=160)
    sources: list[Source] = Field(min_length=1, max_length=100)
    nodes: list[Node] = Field(min_length=1, max_length=250)
    edges: list[Edge] = Field(default_factory=list, max_length=1000)
    events: list[Event] = Field(default_factory=list, max_length=500)

    @field_validator('name', 'legal_basis', 'case_reference')
    @classmethod
    def stripped(cls, value):
        return value.strip()


class AlertReview(Strict):
    status: Literal['in_review', 'explained', 'confirmed']
    reason: str = Field(min_length=10, max_length=2000)
    evidence_ref: str = Field(default='', max_length=500)
    expected_revision: int = Field(ge=0)


def analyze(data: InvestigationInput, documents):
    """Valida as referências cruzadas e calcula a cronologia e os alertas. `documents`: id -> metadados."""
    if len(data.legal_basis) < 5:
        raise ValueError('Finalidade e fundamento jurídico documentados são obrigatórios.')
    source_ids = [s.id for s in data.sources]
    if len(set(source_ids)) != len(source_ids):
        raise ValueError('IDs de fonte duplicados.')
    registered = [n.cnpj for n in data.nodes if n.cnpj]
    if len(set(registered)) != len(registered) or any(n.cnpj and n.kind != 'company' for n in data.nodes):
        raise ValueError('Use cada CNPJ uma única vez e somente em entidades do tipo empresa.')
    node_ids = [n.id for n in data.nodes]
    if len(set(node_ids)) != len(node_ids):
        raise ValueError('Identificador de entidade duplicado.')
    known = set(source_ids)

    def refs(items, what):
        for item in items:
            missing = [ref for ref in item.source_ids if ref not in known]
            if missing:
                raise ValueError(f'{what} cita fonte inexistente: {", ".join(missing)}.')

    refs(data.nodes, 'Entidade')
    refs(data.edges, 'Vínculo')
    refs(data.events, 'Evento')
    for edge in data.edges:
        if edge.from_ not in node_ids or edge.to not in node_ids:
            raise ValueError('Vínculo referencia entidade inexistente.')
    for event in data.events:
        if event.entity_id not in node_ids:
            raise ValueError('Evento referencia entidade inexistente.')

    sources = []
    for s in data.sources:
        item = {'id': s.id, 'reference': s.reference.strip(), 'accessed_at': s.accessed_at.isoformat(),
                'status': 'declared', 'document': None}
        if s.document_id:
            doc = documents.get(s.document_id)
            if doc is None:
                raise ValueError(f'Fonte {s.id}: documento não encontrado entre os documentos desta empresa.')
            item.update(status='document', document={k: doc[k] for k in ('id', 'filename', 'sha256')})
        sources.append(item)

    events = sorted(({'date': e.date.isoformat(), 'kind': e.kind, 'entity_id': e.entity_id,
                      'description': e.description.strip(), 'source_ids': e.source_ids} for e in data.events),
                    key=lambda e: (e['date'], e['kind'] != 'tax_assessment'))
    alerts, assessments = [], {}
    for event in events:
        if event['kind'] == 'tax_assessment':
            assessments.setdefault(event['entity_id'], event)
        elif event['kind'] == 'asset_transfer' and event['entity_id'] in assessments:
            assessment = assessments[event['entity_id']]
            if assessment['date'] < event['date']:
                alerts.append({'code': 'transfer_after_assessment', 'entity_id': event['entity_id'],
                               'message': 'Transferência de bem posterior à autuação fiscal da mesma entidade. '
                                          'Conferir titularidade, contraprestação e documentos da transferência.',
                               'evidence': {'assessment': assessment, 'transfer': event}})
    documented = sum(1 for s in sources if s['status'] == 'document')
    return {
        'module': 'patrimonial', 'status': 'Revisão humana necessária' if alerts else 'Sem alertas automáticos',
        'purpose_label': PURPOSES[data.purpose], 'sources': sources, 'events': events, 'alerts': alerts,
        'summary': {'node_count': len(data.nodes), 'edge_count': len(data.edges), 'source_count': len(sources),
                    'documented_sources': documented, 'event_count': len(events), 'alert_count': len(alerts)},
        'method': 'Comparação cronológica de eventos declarados para a mesma entidade.',
        'limitations': LIMITATIONS,
    }


def register_patrimonial_routes(app, engine, current_user, owned, event, uid, now):
    @app.get('/patrimonial.js', include_in_schema=False)
    def script():
        return FileResponse(Path(__file__).with_name('patrimonial.js'), media_type='application/javascript')

    def checked(c, investigation_id, user):
        row = dict(owned(c, investigations, investigation_id, user))
        try:
            data, assessment = json.loads(row['input_json']), json.loads(row['assessment_json'])
        except ValueError:
            raise HTTPException(409, 'Falha de integridade da investigação patrimonial.')
        if sha256_text(canonical({'input': data, 'assessment': assessment})) != row['evidence_sha256']:
            raise HTTPException(409, 'Falha de integridade da investigação patrimonial.')
        return row, data, assessment

    def alert_states(c, row, assessment, user):
        states = [{'alert_index': i, 'status': 'pending', 'revision': 0, 'history': []}
                  for i in range(len(assessment['alerts']))]
        previous = {i: row['evidence_sha256'] for i in range(len(states))}
        rows = c.execute(select(alert_reviews).where(
            alert_reviews.c.investigation_id == row['id'], alert_reviews.c.tenant_id == user['tenant_id'])
            .order_by(alert_reviews.c.alert_index, alert_reviews.c.revision)).mappings()
        for review in rows:
            i = review['alert_index']
            if not 0 <= i < len(states) or review['revision'] != states[i]['revision'] + 1 \
                    or review['previous_sha256'] != previous[i] \
                    or sha256_text(review['previous_sha256'] + review['content_json']) != review['evidence_sha256']:
                raise HTTPException(409, 'Falha de integridade do histórico de revisão dos alertas.')
            content = json.loads(review['content_json'])
            states[i].update(status=content['status'], revision=review['revision'])
            states[i]['history'].append({'revision': review['revision'], 'created_at': review['created_at'],
                                         'created_by': content['created_by_email'], **{
                                             k: content[k] for k in ('status', 'reason', 'evidence_ref')},
                                         'previous_sha256': review['previous_sha256'],
                                         'evidence_sha256': review['evidence_sha256']})
            previous[i] = review['evidence_sha256']
        return states

    def full(c, row, data, assessment, user):
        return {'id': row['id'], 'company_id': row['company_id'], 'name': row['name'],
                'created_at': row['created_at'], 'created_by': row['created_by'],
                'evidence_sha256': row['evidence_sha256'], 'input': data, 'assessment': assessment,
                'alert_states': alert_states(c, row, assessment, user)}

    @app.get('/api/patrimonial/catalog')
    def catalog(user=Depends(current_user)):
        example = json.loads(Path(__file__).with_name('patrimonial-example.json').read_text(encoding='utf-8'))
        return {'kinds': KINDS, 'relations': RELATIONS, 'purposes': PURPOSES, 'event_kinds': EVENT_KINDS,
                'review_status': REVIEW_STATUS, 'example': example}

    @app.post('/api/companies/{company_id}/patrimonial', status_code=201)
    def create(company_id: str, data: InvestigationInput, user=Depends(current_user)):
        with engine.begin() as c:
            owned(c, db.companies, company_id, user)
            wanted = {s.document_id for s in data.sources if s.document_id}
            documents = {}
            if wanted:
                documents = {r['id']: dict(r) for r in c.execute(
                    select(db.documents.c.id, db.documents.c.filename, db.documents.c.sha256).where(
                        db.documents.c.id.in_(wanted), db.documents.c.tenant_id == user['tenant_id'],
                        db.documents.c.company_id == company_id)).mappings()}
            try:
                assessment = analyze(data, documents)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            stored = data.model_dump(mode='json', by_alias=True)
            row = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id, 'name': data.name,
                   'created_by': user['id'], 'created_at': now(), 'input_json': canonical(stored),
                   'assessment_json': canonical(assessment),
                   'evidence_sha256': sha256_text(canonical({'input': stored, 'assessment': assessment}))}
            c.execute(investigations.insert().values(**row))
            event(c, user, 'patrimonial_investigation', row['id'])
            return full(c, row, stored, assessment, user)

    @app.get('/api/companies/{company_id}/patrimonial')
    def history(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
                user=Depends(current_user)):
        with engine.connect() as c:
            owned(c, db.companies, company_id, user)
            rows = c.execute(select(investigations.c.id, investigations.c.name, investigations.c.created_at,
                                    investigations.c.evidence_sha256).where(
                investigations.c.tenant_id == user['tenant_id'], investigations.c.company_id == company_id)
                .order_by(investigations.c.created_at.desc(), investigations.c.id).offset(offset).limit(limit)).mappings()
            return [dict(r) for r in rows]

    @app.get('/api/patrimonial/{investigation_id}')
    def detail(investigation_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            return full(c, *checked(c, investigation_id, user), user)

    @app.post('/api/patrimonial/{investigation_id}/alerts/{alert_index}/reviews', status_code=201)
    def review(investigation_id: str, alert_index: int, data: AlertReview, user=Depends(current_user)):
        try:
            return record_review(investigation_id, alert_index, data, user)
        except IntegrityError:
            raise HTTPException(409, 'Este alerta recebeu outra revisão. Reabra a investigação antes de registrar a sua.')

    def record_review(investigation_id, alert_index, data, user):
        with engine.begin() as c:
            row, stored, assessment = checked(c, investigation_id, user)
            if not 0 <= alert_index < len(assessment['alerts']):
                raise HTTPException(422, 'Alerta não pertence a esta investigação.')
            state = alert_states(c, row, assessment, user)[alert_index]
            if state['revision'] != data.expected_revision:
                raise HTTPException(409, 'Este alerta recebeu outra revisão. Reabra a investigação antes de registrar a sua.')
            previous = state['history'][-1]['evidence_sha256'] if state['history'] else row['evidence_sha256']
            content = canonical({'status': data.status, 'reason': data.reason.strip(),
                                 'evidence_ref': data.evidence_ref.strip(), 'created_by_email': user['email'],
                                 'alert_code': assessment['alerts'][alert_index]['code']})
            c.execute(alert_reviews.insert().values(
                id=uid(), tenant_id=user['tenant_id'], investigation_id=row['id'], alert_index=alert_index,
                revision=state['revision'] + 1, created_by=user['id'], created_at=now(), content_json=content,
                previous_sha256=previous, evidence_sha256=sha256_text(previous + content)))
            event(c, user, 'patrimonial_alert_review', row['id'])
            return full(c, row, stored, assessment, user)

