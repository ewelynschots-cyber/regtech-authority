"""Conferência assistida da operação. Não calcula obrigação tributária."""
import csv
import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException

from reg_fin_001.audit import audit_csv, FIELDS
from src.platform.domain import normalize_cnpj

URL = 'https://api.cnpja.com/v2/establishments/'


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def ledger(text, document):
    """Um documento por lançamento. A comparação usa o lado devedor, sem somar as duas pontas."""
    stream = csv.DictReader(StringIO(text), strict=True)
    if tuple(stream.fieldnames or []) != FIELDS:
        raise ValueError('Use o cabeçalho do modelo de diário.')
    entries, seen = {}, set()
    for index, row in enumerate(stream, 1):
        if index > 5000 or None in row or None in row.values():
            raise ValueError('Limite de 5.000 linhas. Confira a estrutura do diário.')
        for field in ('debit', 'credit'):
            if not re.fullmatch(r'[0-9]{1,14}(?:[.][0-9]{1,2})?', row[field].strip() or '0'):
                raise ValueError(f'Valor inválido na linha {index+1}. Use ponto decimal.')
        key = row['entry_id'].strip()
        ref = row['document_id'].strip()
        day = date.fromisoformat(row['date'].strip()).isoformat()
        item = entries.setdefault(key, dict(day=day, ref=ref, debit=Decimal(0), credit=Decimal(0)))
        if not ref or (day, ref) != (item['day'], item['ref']):
            raise ValueError('Informe a mesma data e documento nas partidas de cada lançamento.')
        if ref == document:
            seen.add(key)
        for field in ('debit','credit'):
            item[field] += Decimal(row[field].strip() or '0')
    result = audit_csv(text)
    result.update(sha256=sha(text), document=document, matching_entries=sorted(seen),
                  debit=str(sum((entries[k]['debit'] for k in seen), Decimal(0))),
                  credit=str(sum((entries[k]['credit'] for k in seen), Decimal(0))))
    return result


def fiscal(text):
    try:
        root = fromstring(text, forbid_dtd=True)
    except (ParseError, DefusedXmlException, LookupError) as exc:
        raise ValueError('XML inválido ou com declaração externa proibida.') from exc
    ns = '{http://www.portalfiscal.inf.br/nfe}'
    if root.tag not in (ns+'NFe',ns+'nfeProc'):
        raise ValueError('Informe uma NF-e com namespace nacional.')
    for element in root.iter():
        if element.tag.startswith(ns):
            element.tag = element.tag[len(ns):]
    nodes = root.findall('NFe/infNFe' if root.tag=='nfeProc' else 'infNFe')
    if len(nodes)!=1:
        raise ValueError('Informe uma única NF-e.')
    info = nodes[0]
    def get(node, path, optional=False):
        values=node.findall(path)
        if not values and optional:
            return None
        if len(values)!=1 or not (values[0].text or '').strip():
            raise ValueError('Campo ausente ou duplicado na NF-e: '+path)
        return values[0].text.strip()
    def cash(node,path,optional=False):
        value=get(node,path,optional)
        if value is None:
            return None
        if not re.fullmatch(r'[0-9]{1,13}(?:[.][0-9]{1,2})?',value):
            raise ValueError('Valor inválido na NF-e: '+path)
        return Decimal(value)
    items=info.findall('det')
    if not 1 <= len(items) <= 990:
        raise ValueError('Quantidade de itens da NF-e inválida.')
    products=Decimal(0)
    for item in items:
        include=get(item,'prod/indTot')
        if include not in ('0','1'):
            raise ValueError('Indicador indTot inválido.')
        if include=='1':
            products+=cash(item,'prod/vProd')
    checks={}
    for name,path,total in [
        ('Produtos','', 'ICMSTot/vProd'),
        ('ICMS','ICMS/*/vICMS','ICMSTot/vICMS'),
        ('IBS','IBSCBS/gIBSCBS/vIBS','IBSCBSTot/gIBS/vIBS'),
        ('CBS','IBSCBS/gIBSCBS/gCBS/vCBS','IBSCBSTot/gCBS/vCBS')]:
        declared=cash(info,'total/'+total,True)
        parts=[cash(i,'imposto/'+path,True) for i in items] if path else [products]
        amounts=[v for v in parts if v is not None]
        if declared is None and not amounts:
            continue
        actual=sum(amounts,Decimal(0))
        checks[name]=dict(declared=str(declared) if declared is not None else None,
                          items=str(actual) if amounts else None,
                          difference=str(declared-actual) if declared is not None and amounts else None)
    return dict(sha256=sha(text), issuer=normalize_cnpj(get(info,'emit/CNPJ')),
                number=get(info,'ide/nNF'), date=date.fromisoformat(get(info,'ide/dhEmi')[:10]).isoformat(),
                total=str(cash(info,'total/ICMSTot/vNF')), checks=checks, item_count=len(items))


def registry(cnpj):
    url=URL+normalize_cnpj(cnpj)
    record=dict(url=url,cnpj=cnpj,checked_at=datetime.now(timezone.utc).isoformat(),available=False)
    try:
        with httpx.Client(timeout=7,follow_redirects=False) as client:
            with client.stream('GET',url) as response:
                response.raise_for_status()
                body=bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body)>2000000:
                        raise ValueError()
        data=json.loads(body)
        if normalize_cnpj(str(data['taxId']))!=cnpj:
            raise ValueError()
        status=data['status']['label']
        name=data['company']['legalName']
        if not all(isinstance(v,str) and 0<len(v.strip())<=300 for v in (name,status)):
            raise ValueError()
        partners=set()
        for entry in data['company'].get('partners') or []:
            if not isinstance(entry,dict) or not isinstance(entry.get('person'),dict):
                continue
            try:
                partners.add(normalize_cnpj(str(entry['person'].get('taxId',''))))
            except ValueError:
                continue
        record.update(corporate_partners=sorted(partners),available=True,name=name,status=status,updated_at=data.get('updatedAt'),sha256=hashlib.sha256(body).hexdigest())
    except (httpx.HTTPError,ValueError,KeyError,TypeError,ImportError,RecursionError):
        record['message']='Consulta indisponível ou resposta incompatível. Verifique a fonte.'
    return record


def reconcile(data, company, external):
    result=dict(registry=external, checks=[], limits=[
        'Valores e documentos declarados exigem conferência do analista. Sem validação de assinatura ou autorização da NF-e.',
        'Somas fiscais são indicativas. Conferir regime, créditos, exceções, período e ajustes antes de concluir.',
        'O diário deve conter somente a contabilização da operação, sem liquidações, estornos ou reclassificações.'])
    def note(code, title, detail, action, category='inconsistency'):
        result['checks'].append(dict(code=code,category=category,title=title,observed=detail,
                                     action=action,source='integrated'))
    invoice=data.invoice_total
    if data.nfe_xml:
        n=result['nfe']=fiscal(data.nfe_xml)
        total=Decimal(n['total'])
        if n['issuer']!=company['cnpj']:
            note('issuer_diff','Emitente diferente da contratada',n['issuer'],'Verificar emissão por terceiro e origem da mercadoria.')
        if invoice is not None and invoice!=total:
            note('invoice_xml','Fatura e NF-e divergem',f'Fatura {invoice} e NF-e {total}.','Conferir parcelas e documentos substituídos.')
        if invoice is None and total!=data.contract.value:
            note('contract_xml','NF-e e contrato divergem',f'NF-e {total} e contrato {data.contract.value}.','Verificar aditivos e entregas parciais.')
        if not data.contract.start.isoformat()<=n['date']<=data.contract.end.isoformat():
            note('date_xml','Emissão fora do período contratual',n['date'],'Verificar competência e entrega.','context')
        for tax, values in n['checks'].items():
            delta=values['difference']
            if delta is None or Decimal(delta)!=0:
                note('tax_'+tax,tax+' · revisar totalização',
                     'Diferença de R$ '+delta if delta else 'Dados insuficientes para comparar itens e total.',
                     'Reconciliar os itens com o total e validar o tratamento fiscal aplicável.','gap' if delta is None else 'context')
        invoice=total
    if data.ledger_csv:
        if not data.ledger_document:
            raise ValueError('Informe o document_id que identifica a operação no diário.')
        book=result['ledger']=ledger(data.ledger_csv,data.ledger_document)
        if book['findings']:
            note('unbalanced','Partidas sem equilíbrio',str(len(book['findings']))+' lançamento(s).','Revisar contas, débitos e créditos no diário.')
        if not book['matching_entries']:
            note('no_entry','Documento ausente no diário',data.ledger_document,'Verificar a referência e o período.','gap')
        elif invoice is None:
            note('no_invoice','Sem valor de fatura para conciliar',data.ledger_document,'Anexar XML ou informar a fatura.','gap')
        elif Decimal(book['debit'])!=invoice or Decimal(book['credit'])!=invoice:
            note('ledger_difference','Diário diverge do documento',
                 f"Débitos {book['debit']}, créditos {book['credit']}, documento {invoice}.",
                 'Conferir se o recorte representa somente o reconhecimento inicial da operação.')
    for i,row in enumerate(external):
        if not row['available']:
            note('source_missing_'+str(i),'Fonte externa indisponível',row['cnpj'],'Repetir consulta antes de decidir.','gap')
        elif row['status'].strip().casefold()!='ativa':
            note('status_'+str(i),'Conferir situação cadastral',row['cnpj']+' · '+row['status'],'Validar na Receita Federal.','context')
    if len(external)==2 and all(row['available'] for row in external):
        a,b=external
        shared=set(a['corporate_partners']) & set(b['corporate_partners'])
        if shared:
            note('shared_company','Sócia pessoa jurídica em comum',', '.join(sorted(shared)),
                 'Conferir participação, datas e beneficiários finais nos atos societários.','context')
        if a['cnpj'] in b['corporate_partners'] or b['cnpj'] in a['corporate_partners']:
            note('direct_company','Participação societária entre as partes',
                 'Uma das empresas aparece no quadro societário da outra.',
                 'Conferir autorização do pagamento e eventual conflito de interesses.','context')
    return result


def opinion(report):
    findings=report['assessment']['findings']
    unresolved=[f for f,s in zip(findings,report['finding_states']) if s['status']!='explained']
    plan=report['investigation_plan']
    links=(plan['beneficiary'] or {}).get('relationships',{})
    attention=any(f['category'] in ('inconsistency','combined') for f in unresolved)
    network_count=sum(len(n['links']) for n in links.get('networks',[]))
    if attention or plan['alerts'] or plan['integrity_exclusions']:
        decision='Aprofundar diligência antes de liberar recursos'
    elif unresolved or links.get('matches') or network_count or plan['integrity_exclusions'] or plan['truncated']:
        decision='Completar conferências e documentar a decisão'
    else:
        decision='Submeter à revisão humana'
    return dict(recommendation=decision, open_findings=len(unresolved), reasons=[
        dict(title=f['title'],source=f['source'],observed=f['observed'],action=f['action']) for f in unresolved],
        active_alerts=len(plan['alerts']),profile_matches=len(links.get('matches',[])),network_links=network_count,
        limits='Minuta para revisão humana. A consulta de vínculos e alertas reflete a abertura ou exportação. Não comprova fraude nem autoriza pagamento.')
