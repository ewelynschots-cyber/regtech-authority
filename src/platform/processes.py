"""Consultas DataJud preservadas, comparação entre consultas e reconsultas agendadas.

Cada consulta guarda o retorno da fonte e a comparação com a última consulta
conclusiva do mesmo processo na mesma empresa. A comparação diz apenas se os
metadados públicos retornados mudaram; não interpreta o efeito jurídico.
"""
import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, update
from src.platform import storage as db
from src.platform.datajud import lookup_process

CONCLUSIVE = ('found', 'not_found')
SCHEDULER = 'scheduler'


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def utcnow():
    return datetime.now(timezone.utc)


def default_source(number):
    """Consulta real; sem chave configurada a fonte não é chamada."""
    return lookup_process(number, os.getenv('DATAJUD_API_KEY'))


def verified(row):
    """Devolve o registro com a integridade conferida; None se divergente."""
    if digest(row['input_json']) != row['evidence_sha256']:
        return None
    result = {key: value for key, value in dict(row).items() if key != 'input_json'}
    result.update(json.loads(row['input_json']))
    return result


def is_conclusive(payload):
    return payload['status'] in CONCLUSIVE and payload.get('complete') is True


def movement_key(movement):
    return canonical({'dataHora': movement.get('dataHora'), 'nome': movement.get('nome'),
                      'codigo': movement.get('codigo')})


def movements(payload):
    found = {}
    for record in payload.get('records', []):
        for movement in record.get('movimentos') or []:
            if isinstance(movement, dict):
                found[movement_key(movement)] = movement
    return found


def last_updates(payload):
    return sorted({str(r.get('dataHoraUltimaAtualizacao')) for r in payload.get('records', [])
                   if r.get('dataHoraUltimaAtualizacao')})


def compare(previous, payload):
    """Compara com a consulta conclusiva anterior. Falhas não viram 'sem mudança'."""
    if not is_conclusive(payload):
        return {'result': 'not_compared', 'reason': payload.get('error_code') or payload['status']}
    if previous is None:
        return {'result': 'first', 'reason': None}
    before, after = previous['lookup'], payload
    base = {'previous_lookup_id': previous['id'], 'previous_checked_at': before['checked_at'],
            'previous_status': before['status'], 'status': after['status']}
    if digest(canonical(before['records'])) == digest(canonical(after['records'])):
        return {'result': 'unchanged', 'reason': None, **base}
    old, new = movements(before), movements(after)
    added = sorted((new[key] for key in new.keys() - old.keys()),
                   key=lambda m: str(m.get('dataHora') or ''), reverse=True)
    return {'result': 'changed', 'reason': None, **base,
            'previous_last_updates': last_updates(before), 'last_updates': last_updates(after),
            'previous_movement_count': len(old), 'movement_count': len(new),
            'new_movements': added[:20], 'new_movement_count': len(added),
            'removed_movement_count': len(old.keys() - new.keys())}


def previous_conclusive(connection, tenant_id, company_id, number):
    table = db.process_lookups
    rows = connection.execute(select(table).where(
        table.c.tenant_id == tenant_id, table.c.company_id == company_id,
        table.c.process_number == number, table.c.status.in_(CONCLUSIVE),
    ).order_by(table.c.created_at.desc(), table.c.id.desc()).limit(20)).mappings()
    for row in rows:
        entry = verified(row)
        # Registros adulterados não servem de base para a comparação.
        if entry and is_conclusive(entry['lookup']):
            return entry
    return None


def store_lookup(connection, *, tenant_id, company_id, number, origin, created_by, payload):
    comparison = compare(previous_conclusive(connection, tenant_id, company_id, number), payload)
    content = canonical({'lookup': payload, 'comparison': comparison})
    row = {'id': str(uuid.uuid4()), 'tenant_id': tenant_id, 'company_id': company_id,
           'process_number': number, 'origin': origin, 'created_by': created_by,
           'created_at': utcnow().isoformat(), 'status': payload['status'],
           'input_json': content, 'evidence_sha256': digest(content)}
    connection.execute(db.process_lookups.insert().values(**row))
    connection.execute(db.events.insert().values(
        id=str(uuid.uuid4()), tenant_id=tenant_id, user_id=created_by, created_at=row['created_at'],
        action='process_lookup_' + origin, subject_id=row['id']))
    return verified(row)


def next_check_after(payload, moment):
    return (moment + (timedelta(hours=24) if is_conclusive(payload) else timedelta(hours=1))).isoformat()


def run_due(engine, source=None, limit=20, clock=utcnow):
    """Executa reconsultas vencidas; cada monitor é reservado antes da consulta."""
    source = source or default_source
    table = db.process_monitors
    moment = clock()
    with engine.connect() as connection:
        due = [dict(r) for r in connection.execute(select(table).where(
            table.c.enabled == 1, table.c.next_check <= moment.isoformat()
        ).order_by(table.c.next_check, table.c.id).limit(limit)).mappings()]
    processed = []
    for monitor in due:
        with engine.begin() as connection:
            # Reserva condicional evita consulta duplicada por execuções concorrentes.
            claimed = connection.execute(update(table).where(
                table.c.id == monitor['id'], table.c.enabled == 1,
                table.c.next_check == monitor['next_check'],
            ).values(next_check=(moment + timedelta(minutes=15)).isoformat())).rowcount
        if not claimed:
            continue
        payload = source(monitor['process_number'])
        with engine.begin() as connection:
            entry = store_lookup(connection, tenant_id=monitor['tenant_id'], company_id=monitor['company_id'],
                                 number=monitor['process_number'], origin='scheduled',
                                 created_by=SCHEDULER, payload=payload)
            connection.execute(update(table).where(table.c.id == monitor['id']).values(
                last_lookup_id=entry['id'], next_check=next_check_after(payload, clock())))
        processed.append({'monitor_id': monitor['id'], 'lookup_id': entry['id'],
                          'status': payload['status'], 'comparison': entry['comparison']['result']})
    return processed
