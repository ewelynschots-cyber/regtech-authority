"""Fontes públicas oficiais, URLs fixas, respostas limitadas e sem inferir unidades."""
import calendar
import csv
import io
import json
import re
import unicodedata
import zipfile
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import httpx
from src.platform.domain import normalize_cnpj

BCB='https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata/'
CVM='https://dados.cvm.gov.br/dados/FI/CAD/DADOS/registro_fundo_classe.zip'
BCB_DOCUMENTATION='https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/documentacao#IfDataValores'
# Contrato oficial: Saldo monetário é expresso em R$, não em R$ mil.
# Restringir por relatório, conta e nome evita converter captações em depósitos
# ou somar detalhes e subtotais. Os dados brutos permanecem inalterados.
IFDATA_MONETARY_FIELDS = {
    ('1', '140246'): ('equity', 'patrimonio liquido'),
    ('1', '141870'): ('net_income', 'lucro liquido'),
    ('3', '140228'): ('deposits', 'depositos'),
}

class PublicSourceError(Exception):pass

def normalized(v):
    return ' '.join(unicodedata.normalize('NFKD',str(v)).encode('ascii','ignore').decode().lower().split())

def published_quarters(today):
    result=[]
    for year in range(today.year,today.year-3,-1):
        for month in (12,9,6,3):
            end=date(year,month,calendar.monthrange(year,month)[1])
            if end+timedelta(days=90 if month==12 else 60)<=today: result.append(end)
    return result[:2]

async def download(client,url,params=None,limit=3*1024*1024):
    try:
        async with client.stream('GET',url,params=params) as r:
            r.raise_for_status(); chunks=[];size=0
            async for chunk in r.aiter_bytes():
                size+=len(chunk)
                if size>limit:raise PublicSourceError('Resposta da fonte pública excede limite de leitura.')
                chunks.append(chunk)
            return b''.join(chunks),str(r.url)
    except httpx.HTTPError as exc:
        raise PublicSourceError('Fonte pública indisponível; nenhum campo foi presumido ou preenchido com zero.') from exc

async def odata(client,path,params):
    content,url=await download(client,BCB+path,params)
    try:
        payload=json.loads(content,parse_float=str)
        rows=payload['value']
        if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows) or payload.get('@odata.nextLink'):
            raise ValueError()
        return rows,url
    except (ValueError,KeyError,TypeError) as exc:raise PublicSourceError('Formato incompleto ou inesperado no IFData; preenchimento suspenso.') from exc

# Apenas nomes completos conhecidos; não soma rubricas nem adivinha escalas.
METRICS={'depositos':'deposits','depositos totais':'deposits','patrimonio liquido':'equity',
         'lucro liquido':'net_income','resultado liquido':'net_income','indice de basileia':'capital_ratio_percent'}

def map_metrics(rows, *, official_ifdata=False):
    result={};unmapped=[];seen=set()
    for row in rows:
        name=normalized(row.get('NomeColuna',''));field=METRICS.get(name)
        official_field = None
        if official_ifdata:
            schema = IFDATA_MONETARY_FIELDS.get((str(row.get('NumeroRelatorio')), str(row.get('Conta'))))
            base_name = normalized(str(row.get('NomeColuna','')).split('\n')[0])
            if schema and base_name == schema[1] and row.get('TipoInstituicao') == 3:
                field, official_field = schema[0], schema[0]
            else:
                if field or schema:
                    unmapped.append('Rubrica fora do contrato de preenchimento IFData: '+name)
                continue
        if not field:continue
        desc=normalized(row.get('DescricaoColuna',''))
        unit=normalized(row.get('Unidade',''))+' '+desc
        try:
            value=Decimal(str(row['Saldo']))
            if not value.is_finite():raise InvalidOperation()
            if official_field:
                declared_unit=normalized(row.get('Unidade',''))
                if declared_unit and declared_unit not in ('r$','reais','brl'):
                    raise ValueError('Unidade em conflito com o contrato IFData.')
                factor=Decimal('1')
            elif field=='capital_ratio_percent':
                if '%' not in unit and 'percentual' not in unit:raise ValueError('Unidade percentual não explícita')
                factor=Decimal('1')
            elif 'milhoes de reais' in unit:factor=Decimal('1000000')
            elif 'milhares de reais' in unit or 'reais mil' in unit or 'r$ mil' in unit:factor=Decimal('1000')
            elif 'reais' in unit or 'r$' in unit:factor=Decimal('1')
            else:raise ValueError('Unidade monetária não explícita')
            if field in seen:result.pop(field,None);unmapped.append('Rubricas ambíguas: '+name)
            else:
                mapped=value*factor
                if field=='capital_ratio_percent' and not 0<=mapped<=1000:raise ValueError()
                if field!='capital_ratio_percent' and (abs(mapped)>Decimal('999999999999999.99') or mapped.as_tuple().exponent < -2):raise ValueError()
                if field=='deposits' and mapped<0:raise ValueError()
                result[field]=str(mapped)
            seen.add(field)
        except (KeyError,InvalidOperation,ValueError):unmapped.append('Exige conferência de unidade/valor: '+name)
    return result,unmapped

async def fetch_issuer(cnpj, client=None, today=None):
    cnpj=normalize_cnpj(cnpj);today=today or datetime.now(timezone.utc).date()
    if client is None:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            return await fetch_issuer(cnpj,client,today)
    periods=[];responses=[];registry=None;notices=[]
    for end in published_quarters(today):
        ym=end.year*100+end.month
        rows,url=await odata(client,'IfDataCadastro(AnoMes=@AnoMes)',{'@AnoMes':ym,'$filter':f"CodInst eq '{cnpj[:8]}'",'$format':'json','$top':2})
        responses.append({'url':url,'data':rows})
        # Filtro também validado localmente: nunca associar por nome aproximado.
        matches=[r for r in rows if str(r.get('CodInst','')).zfill(8)==cnpj[:8] and str(r.get('Data'))==str(ym)]
        if len(matches)!=1:
            notices.append(f'{end}: instituição individual não identificada unicamente pelo CNPJ raiz.');continue
        registered=matches[0]
        if registry is None:registry=registered
        values=[]; urls=[]
        for report in ('1','3'):
            report_rows,url=await odata(client,'IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,Relatorio=@Relatorio)',
                {'@AnoMes':ym,'@TipoInstituicao':3,'@Relatorio':f"'{report}'",'$filter':f"CodInst eq '{cnpj[:8]}'",'$format':'json','$top':500})
            responses.append({'url':url,'data':report_rows});urls.append(url)
            for row in report_rows:
                if (str(row.get('CodInst','')).zfill(8)!=cnpj[:8] or str(row.get('AnoMes'))!=str(ym)
                    or row.get('TipoInstituicao')!=3 or str(row.get('NumeroRelatorio'))!=report):
                    raise PublicSourceError('Identidade, data-base ou escopo incompatível na resposta IFData; preenchimento suspenso.')
            values.extend(report_rows)
        metrics,warnings=map_metrics(values,official_ifdata=True);notices.extend(warnings)
        periods.append({'as_of':str(end),'reference':'Banco Central / IFData — Resumo e Passivo individuais — '+' | '.join(urls),**metrics})
    return {'source':'Banco Central do Brasil / IFData','queried_at':datetime.now(timezone.utc).isoformat(),
        'requested_cnpj':cnpj,'registry':registry,'suggestions':{'periods':periods,'financial_scope':'IFData — instituição individual; conferir consistência das rubricas e unidade nas duas datas-base'},
        'raw_responses':responses,
        'mapping':{'version':'ifdata-individual-brl-v1','monetary_unit':'BRL','scale':'1','documentation_url':BCB_DOCUMENTATION,
                   'description':'Saldo: Valor da conta ou indicador (Valores monetários em R$). Mapeamento restrito a relatório, conta e nome; demais indicadores não presumidos.'},
        'notices':notices+['CNPJ raiz identifica instituição individual; conglomerado prudencial não equivale automaticamente ao conglomerado do FGC.',
        'Ausências permanecem vazias. Taxas de CDB, posição do investidor e FGC não são fornecidos por esta consulta.']}

async def fetch_fund(cnpj,client=None):
    cnpj=normalize_cnpj(cnpj)
    if client is None:
        async with httpx.AsyncClient(timeout=25,follow_redirects=False) as client:return await fetch_fund(cnpj,client)
    raw,url=await download(client,CVM,limit=30*1024*1024)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos=archive.infolist()
            if sum(i.file_size for i in infos)>160*1024*1024:raise ValueError()
            fundinfo=next(i for i in infos if i.filename.rsplit('/',1)[-1]=='registro_fundo.csv')
            classinfo=next(i for i in infos if i.filename.rsplit('/',1)[-1]=='registro_classe.csv')
            def rows(info):
                with archive.open(info) as f:content=f.read()
                try:text=content.decode('utf-8-sig')
                except UnicodeDecodeError:text=content.decode('latin-1')
                yield from csv.DictReader(io.StringIO(text),delimiter=';')
            fund=next((r for r in rows(fundinfo) if re.sub(r'\D','',r.get('CNPJ_Fundo',''))==cnpj),None)
            if not fund:raise PublicSourceError('Fundo não localizado no cadastro CVM consultado; isso não comprova irregularidade.')
            if not fund.get('ID_Registro_Fundo') or not fund.get('Denominacao_Social'):raise ValueError()
            classes=[r for r in rows(classinfo) if r.get('ID_Registro_Fundo')==fund.get('ID_Registro_Fundo')]
            return {'source':'CVM — Cadastro de fundos e classes','url':url,'queried_at':datetime.now(timezone.utc).isoformat(),
                'requested_cnpj':cnpj,'registry':fund,'classes':classes,
                'suggestions':{'fund_cnpj':cnpj,'fund_name':fund.get('Denominacao_Social','')},
                'notices':['Cadastro público não comprova lastro, elegibilidade de crédito ou regularidade da operação. Selecione a classe; não é escolhida automaticamente.']}
    except (zipfile.BadZipFile,StopIteration,ValueError,UnicodeError,csv.Error,KeyError) as exc:
        raise PublicSourceError('Formato do cadastro CVM não reconhecido; preenchimento suspenso.') from exc
