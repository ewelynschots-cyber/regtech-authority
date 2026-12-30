"""Comparação por identificadores, limitada à organização e às versões indicadas."""
import json
from collections import defaultdict, deque

from sqlalchemy import select

from src.platform import storage as db
from src.platform.diligence import normalized, address_key
from src.platform.patrimonial import investigations, canonical, sha256_text, RELATIONS

ROLES = {'owner': 'sócio', 'director': 'administrador', 'representative': 'representante',
         'ubo': 'beneficiário final'}


def compare_profiles(left, right):
    matches = []
    for a in left['persons']:
        for b in right['persons']:
            same_name = normalized(a['name']) == normalized(b['name'])
            if a.get('cpf') and b.get('cpf'):
                if a['cpf'] != b['cpf']:
                    continue
                conflict = (not same_name or any(p['identity_status'] == 'inconsistent' for p in (a,b))
                            or (a.get('birth_date') and b.get('birth_date') and a['birth_date'] != b['birth_date']))
                code = 'identity_conflict' if conflict else 'same_cpf'
                title = 'Mesmo CPF com dados divergentes' if conflict else 'Mesmo CPF nos dois perfis'
            elif same_name:
                code, title = 'name_only', 'Coincidência de nome sem CPF comparável. Verificar homônimo'
            else:
                continue
            roles = [' / '.join(ROLES[r] for r in p['roles']) for p in (a,b)]
            matches.append(dict(code=code, title=title, name=a['name'], roles=roles,
                                positions=[left['persons'].index(a),right['persons'].index(b)]))
    key = address_key(left['address'])
    if key and key == address_key(right['address']):
        matches.append(dict(code='address', title='Mesmo endereço base. Conferir complemento e escritório compartilhado'))
    return matches


def network_links(data, payer, recipient):
    nodes = {n['id']:n for n in data['nodes']}
    ids = {n['cnpj']:n['id'] for n in nodes.values() if n.get('cnpj')}
    if not {payer,recipient} <= ids.keys():
        return None
    a,b = ids[payer],ids[recipient]
    incoming, assets = defaultdict(list), defaultdict(dict)
    for edge in data['edges']:
        src,dst = edge['from'],edge['to']
        if edge['relation']=='owns' and nodes[src]['kind']=='company' and nodes[dst]['kind']=='asset':
            assets[src][dst] = edge
        if (nodes[dst]['kind']=='company' and nodes[src]['kind'] in ('person','company')
                and edge['relation'] in ('partner','beneficial_owner','administrator','owns')):
            incoming[dst].append(edge)

    def paths(root):
        found = {root:[]}
        queue = deque([root])
        while queue:
            current = queue.popleft()
            for e in sorted(incoming[current], key=lambda edge: edge["relation"] not in ("partner", "owns")):
                src = e['from']
                if src in found or (current != root and e['relation']=='administrator'):
                    continue
                found[src] = [e] + found[current]
                if nodes[src]['kind']=='company' and e['relation'] in ('partner','owns'):
                    queue.append(src)
        return found

    def link(kind, title, edges):
        return dict(code=kind, title=title, path=[
            dict(origin=nodes[e['from']]['label'], relation=RELATIONS[e['relation']],
                 target=nodes[e['to']]['label'], sources=e['source_ids']) for e in edges])

    left,right = paths(a),paths(b)
    result = []
    for node in (a,b):
        path = (right if node==a else left).get(node)
        if path:
            result.append(link('directed','Relação declarada entre as empresas',path))
    for node in sorted((left.keys() & right.keys()) - {a,b}):
        edges = left[node]+right[node]
        if not any(e['from'] in (a,b) for e in edges):
            result.append(link('shared_party','Participante comum declarado',edges))
    for asset in sorted(assets[a].keys() & assets[b].keys()):
        result.append(link('asset','Mesmo bem indicado para ambas as empresas',[assets[a][asset],assets[b][asset]]))
    return result


def relationship_check(c, tenant, company_id, cnpj, beneficiary):
    result = dict(profiles=[], matches=[], networks=[], warnings=[])
    profiles = []
    for side, identifier in [('Contratada',company_id),('Beneficiária',beneficiary['company_id'])]:
        if not identifier:
            result['warnings'].append(side+' sem cadastro interno.')
            continue
        t = db.diligence_profiles
        row = c.execute(select(t).where(t.c.tenant_id==tenant,t.c.company_id==identifier)
                        .order_by(t.c.created_at.desc(),t.c.id.desc()).limit(1)).mappings().first()
        if not row:
            result['warnings'].append(side+' sem perfil de diligência.')
            continue
        if sha256_text(row['input_json']) != row['evidence_sha256']:
            result['warnings'].append(side+' com falha de integridade no perfil. Comparação suspensa.')
            continue
        profiles.append(json.loads(row['input_json'])['profile'])
        result['profiles'].append(dict(side=side,id=row['id'],created_at=row['created_at'],sha256=row['evidence_sha256']))
    if len(profiles)==2:
        result['matches'] = compare_profiles(*profiles)
    t = investigations
    ids = [i for i in (company_id,beneficiary['company_id']) if i]
    rows = c.execute(select(t).where(t.c.tenant_id==tenant,t.c.company_id.in_(ids))
                     .order_by(t.c.created_at.desc(),t.c.id.desc()).limit(21)).mappings().all()
    if len(rows)>20:
        result['warnings'].append('Recorte das 20 investigações mais recentes.')
    for row in rows[:20]:
        data = json.loads(row['input_json'])
        if sha256_text(canonical(dict(input=data,assessment=json.loads(row['assessment_json'])))) != row['evidence_sha256']:
            result['warnings'].append('Investigação excluída por falha de integridade: '+row['id'])
            continue
        links = network_links(data,cnpj,beneficiary['cnpj'])
        if links is not None:
            result['networks'].append(dict(id=row['id'],created_at=row['created_at'],sha256=row['evidence_sha256'],
                                           links=links,case_reference=data['case_reference']))
    if not result['networks']:
        result['warnings'].append('Sem rede com os dois CNPJs identificados. Vincule ambos na mesma investigação patrimonial.')
    return result
