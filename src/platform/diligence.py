"""KYC/KYB documental, coincidências de endereço e candidatos PEP explicáveis."""
import csv
import io
import re
import unicodedata
from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def normalized(value):
    return ' '.join(re.sub(r'[^A-Z0-9 ]', ' ', unicodedata.normalize('NFKD', value).encode('ascii','ignore').decode().upper()).split())


def cpf(value):
    if re.search(r'[^0-9.\s-]', value):raise ValueError('CPF deve conter somente números e pontuação.')
    digits=re.sub(r'\D','',value)
    if len(digits)!=11 or len(set(digits))==1:raise ValueError('CPF inválido.')
    for n in (9,10):
        check=(sum(int(v)*w for v,w in zip(digits[:n],range(n+1,1,-1)))*10)%11
        if int(digits[n])!=(0 if check==10 else check):raise ValueError('Dígitos verificadores do CPF inválidos.')
    return digits


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)


class Evidence(Strict):
    reference: str=Field(default='',max_length=1000)
    document_id: str|None=Field(default=None,min_length=1,max_length=36)
    page: int|None=Field(default=None,ge=1,le=300)
    @model_validator(mode='after')
    def linked(self):
        if (self.document_id is None)!=(self.page is None):raise ValueError('Informe PDF e página juntos.')
        return self


class Person(Strict):
    name: str=Field(min_length=3,max_length=200)
    cpf: str|None=Field(default=None,max_length=20)
    birth_date: date|None=None
    roles: list[Literal['owner','director','representative','ubo']]=Field(min_length=1,max_length=4)
    ownership_percent: Decimal|None=Field(default=None,ge=0,le=100,decimal_places=2)
    identity_status: Literal['pending','reviewed','inconsistent']='pending'
    evidence: Evidence=Field(default_factory=Evidence)
    pep_declaration: Literal['unknown','no','yes','related']='unknown'
    pep_details: str=Field(default='',max_length=1000)
    @field_validator('cpf')
    @classmethod
    def valid_cpf(cls,value):return cpf(value) if value else None
    @model_validator(mode='after')
    def valid_person(self):
        if self.birth_date and self.birth_date>date.today():raise ValueError('Nascimento não pode estar no futuro.')
        if not normalized(self.name):raise ValueError('Informe um nome.')
        if len(set(self.roles))!=len(self.roles):raise ValueError('Papéis duplicados.')
        if self.ownership_percent is not None and 'owner' not in self.roles:raise ValueError('Participação direta exige papel de sócio.')
        if self.identity_status=='reviewed' and (not self.cpf or not self.birth_date or not self.evidence.document_id or not self.evidence.reference):
            raise ValueError('Identidade conferida exige CPF, nascimento, PDF/página e referência da conferência.')
        if self.identity_status=='inconsistent' and not self.evidence.reference:raise ValueError('Descreva a inconsistência de identidade.')
        if self.pep_declaration in ('yes','related') and not self.pep_details:raise ValueError('Descreva cargo ou vínculo declarado com PEP.')
        return self


class Address(Strict):
    street: str=Field(default='',max_length=200)
    number: str=Field(default='',max_length=30)
    complement: str=Field(default='',max_length=100)
    city: str=Field(default='',max_length=100)
    state: str=Field(default='',max_length=2)
    postal_code: str=Field(default='',max_length=9)
    kind: Literal['unknown','office','coworking','accountant','residential']='unknown'
    status: Literal['pending','reviewed','inconsistent']='pending'
    evidence: Evidence=Field(default_factory=Evidence)
    @field_validator('state')
    @classmethod
    def uf(cls,v):
        v=v.upper()
        if v and v not in 'AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO'.split():raise ValueError('UF inválida.')
        return v
    @field_validator('postal_code')
    @classmethod
    def zip(cls,v):
        if v and not re.fullmatch(r'\d{5}-?\d{3}',v):raise ValueError('CEP inválido.')
        return v.replace('-','')
    @model_validator(mode='after')
    def checked(self):
        if self.status=='reviewed' and (not all([self.street,self.number,self.city,self.state]) or not self.evidence.document_id or not self.evidence.reference):raise ValueError('Endereço conferido exige endereço completo e PDF/página com referência.')
        if self.status=='inconsistent' and not self.evidence.reference:raise ValueError('Descreva a inconsistência do endereço.')
        return self


class DiligenceProfile(Strict):
    activity: str=Field(default='',max_length=1000)
    operations_status: Literal['pending','reviewed','inconsistent']='pending'
    operations_evidence: Evidence=Field(default_factory=Evidence)
    ownership_status: Literal['partial','declared_complete']='partial'
    ownership_evidence: Evidence=Field(default_factory=Evidence)
    address: Address=Field(default_factory=Address)
    persons: list[Person]=Field(default_factory=list,max_length=30)
    notes: str=Field(default='',max_length=4000)
    @model_validator(mode='after')
    def complete(self):
        ids=[p.cpf for p in self.persons if p.cpf]
        if len(ids)!=len(set(ids)):raise ValueError('CPF duplicado: reúna os papéis da mesma pessoa.')
        if sum((p.ownership_percent or Decimal(0) for p in self.persons if 'owner' in p.roles),Decimal(0))>100:raise ValueError('Participações diretas excedem 100%.')
        if self.operations_status=='reviewed' and (not self.activity or not self.operations_evidence.document_id or not self.operations_evidence.reference):raise ValueError('Operação conferida exige atividade e PDF/página com referência.')
        if self.operations_status=='inconsistent' and not self.operations_evidence.reference:raise ValueError('Descreva a inconsistência operacional.')
        if self.ownership_status=='declared_complete' and (not any('ubo' in p.roles for p in self.persons) or not self.ownership_evidence.document_id or not self.ownership_evidence.reference):raise ValueError('Cadeia declarada completa exige beneficiário final e PDF/página com referência.')
        return self


class PEPImport(Strict):
    label: str=Field(min_length=3,max_length=200)
    reference: str=Field(min_length=3,max_length=1000)
    data_date: date
    kind: Literal['demo','user_provided']
    content: str=Field(min_length=1,max_length=5*1024*1024)
    @field_validator('data_date')
    @classmethod
    def not_future(cls,v):
        if v>date.today():raise ValueError('Data da base não pode estar no futuro.')
        return v


class DiligenceRequest(Strict):
    profile_id: str=Field(min_length=1,max_length=36)
    pep_source_id: str|None=Field(default=None,min_length=1,max_length=36)
    source_max_age_days: int=Field(default=90,ge=1,le=3650)


class DiligenceReview(Strict):
    decision: Literal['request_information','record_review','investigate']
    rationale: str=Field(min_length=10,max_length=4000)
    person_index: int|None=Field(default=None,ge=0,le=29)
    candidate_index: int|None=Field(default=None,ge=0)
    pep_resolution: Literal['not_assessed','unresolved','confirmed','false_positive']='not_assessed'
    evidence_reference: str=Field(default='',max_length=1000)
    @model_validator(mode='after')
    def resolution(self):
        if (self.person_index is None)!=(self.candidate_index is None):raise ValueError('Informe pessoa e candidato juntos.')
        if self.pep_resolution!='not_assessed' and self.person_index is None:raise ValueError('Selecione a correspondência PEP.')
        if self.pep_resolution in ('confirmed','false_positive') and len(self.evidence_reference)<5:raise ValueError('Informe a evidência da resolução de identidade.')
        return self


TEMPLATE='nome;cpf;cargo;orgao;inicio;fim_exposicao\n'
ALIASES={'nome':'name','Nome_PEP':'name','cpf':'cpf','CPF':'cpf','cargo':'role','Descrição_Função':'role','orgao':'agency','Nome_Órgão':'agency','inicio':'start','Data_Início_Exercício':'start','fim_exposicao':'exposure_end','Data_Fim_Carência':'exposure_end'}


def parse_date(v):
    if not v.strip():return None
    if re.fullmatch(r'\d{2}/\d{2}/\d{4}',v):v=v[6:]+'-'+v[3:5]+'-'+v[:2]
    return date.fromisoformat(v).isoformat()


def parse_pep(content):
    if len(content.encode('utf-8'))>5*1024*1024:raise ValueError('A base deve ter até 5 MiB em UTF-8.')
    reader=csv.DictReader(io.StringIO(content.lstrip('\ufeff')),delimiter=';',strict=True)
    columns=reader.fieldnames or []
    if len(columns)!=len(set(columns)):raise ValueError('Colunas duplicadas.')
    mapped=[ALIASES[c] for c in columns if c in ALIASES]
    if len(mapped)!=len(set(mapped)) or not {'name','cpf','role','agency','start','exposure_end'}<=set(mapped):raise ValueError('Use o modelo CSV ou as colunas do cadastro PEP da CGU.')
    rows=[]
    for row in reader:
        if len(rows)>=50000:raise ValueError('Limite de 50 mil linhas por importação.')
        if None in row or any(v is None for v in row.values()):raise ValueError('Linha CSV incompleta.')
        r={ALIASES[k]:v.strip() for k,v in row.items() if k in ALIASES}
        if not 3<=len(r['name'])<=200 or not normalized(r['name']) or not r['role'] or not r['agency']:raise ValueError('Nome, cargo e órgão obrigatórios.')
        if any(len(v)>500 for v in r.values()):raise ValueError('Campo PEP muito longo.')
        raw=re.sub(r'[.\s-]','',r['cpf'])
        if raw:
            if re.fullmatch(r'\d{11}',raw):raw=cpf(raw)
            elif not re.fullmatch(r'[0-9*]{11}',raw) or sum(c.isdigit() for c in raw)<6:raise ValueError('CPF da base deve ser válido, vazio ou mascarado com ao menos seis dígitos.')
        r['cpf']=raw
        r['start']=parse_date(r['start']);r['exposure_end']=parse_date(r['exposure_end'])
        if r['start'] and r['exposure_end'] and r['start']>r['exposure_end']:raise ValueError('Datas da base PEP fora de ordem.')
        r['normalized_name']=normalized(r['name']);r['row']=len(rows)+2;rows.append(r)
    if not rows:raise ValueError('Base PEP vazia.')
    return rows


def pep_candidates(person,rows,today):
    matches=[];person_name=normalized(person['name'])
    for row in rows:
        name_match=person_name==row.get('normalized_name',normalized(row['name']))
        source_cpf=row['cpf'];person_cpf=person.get('cpf')
        exact=bool(person_cpf and source_cpf==person_cpf)
        masked=bool(person_cpf and '*' in source_cpf and all(a=='*' or a==b for a,b in zip(source_cpf,person_cpf)))
        if not (name_match or exact):continue
        conflict=bool(name_match and person_cpf and source_cpf and not (exact or masked))
        reason='cpf_exact' if exact else 'name_cpf_conflict' if conflict else 'name_masked_cpf' if masked else 'name_only'
        temporal='unknown_dates' if not row['start'] or not row['exposure_end'] else 'past_exposure' if row['exposure_end']<today.isoformat() else 'future_start' if row['start']>today.isoformat() else 'within_source_period'
        if len(matches)>=100:break
        matches.append({'index':len(matches),'basis':reason,'name_agrees':name_match,'period_status':temporal,'entry':row})
    return matches


def address_key(address):
    parts=[normalized(address[k]) for k in ('street','number','city','state')]
    if not all(parts) or parts[1] in ('SN','S N','SEM NUMERO'):return None
    aliases={'R':'RUA','AV':'AVENIDA','AVEN':'AVENIDA','ROD':'RODOVIA','TV':'TRAVESSA'}
    words=parts[0].split();words[0]=aliases.get(words[0],words[0]);parts[0]=' '.join(words)
    return tuple(parts)


def address_matches(profile,others):
    address=profile['address'];key=address_key(address);matches=[]
    if key is None:return matches
    for other in others:
        b=other['address']
        if address_key(b)!=key:continue
        ca,cb=normalized(address['complement']),normalized(b['complement'])
        zip_conflict=bool(address['postal_code'] and b['postal_code'] and address['postal_code']!=b['postal_code'])
        level='postal_conflict' if zip_conflict else 'same_unit' if ca and ca==cb else 'different_units' if ca and cb else 'unit_unknown'
        matches.append({**other,'match_type':level})
    return matches


def assess_diligence(profile,others,source,rows,today,age_limit,registry=None):
    findings=[];kyc=[]
    for i,person in enumerate(profile['persons']):
        missing=[]
        if not person['cpf']:missing.append('CPF não informado')
        if not person['birth_date']:missing.append('Nascimento não informado')
        if person['identity_status']!='reviewed':missing.append('Identidade pendente de conferência' if person['identity_status']=='pending' else 'Inconsistência de identidade declarada')
        candidates=pep_candidates(person,rows,today) if source else []
        pep={'status':'not_checked' if not source else 'candidates' if candidates else 'no_match_in_source','candidates':candidates,'declaration':person['pep_declaration']}
        if person['pep_declaration']=='unknown':missing.append('Declaração PEP não informada')
        if person['pep_declaration'] in ('yes','related'):missing.append('Examinar declaração de exposição política ou vínculo com PEP')
        if not source:missing.append('Triagem PEP não executada: nenhuma base selecionada')
        if len(candidates)>=100:missing.append('Exibição limitada aos primeiros 100 candidatos; refine a identificação e a base.')
        if candidates:missing.append('Revisar possíveis correspondências PEP; nenhuma identidade foi confirmada automaticamente')
        kyc.append({'person_index':i,'name':person['name'],'roles':person['roles'],'identity_status':person['identity_status'],'pending':missing,'pep':pep})
    if not kyc:findings.append('Nenhuma pessoa vinculada: KYC não executado.')
    if profile['ownership_status']!='declared_complete':findings.append('Cadeia societária e beneficiários finais incompletos.')
    if not any('ubo' in p['roles'] for p in profile['persons']):findings.append('Nenhum beneficiário final declarado.')
    if profile['operations_status']!='reviewed':findings.append('Comprovação de atividade operacional pendente ou inconsistente.')
    if profile['address']['status']!='reviewed':findings.append('Endereço pendente de conferência ou com inconsistência declarada.')
    matches=address_matches(profile,others)
    relevant=[m for m in matches if m['match_type'] in ('same_unit','unit_unknown')]
    if matches:findings.append('Há coincidências de endereço na carteira desta organização. Examine complementos e justificativas, inclusive coworking ou escritório contábil.')
    if relevant and (profile['operations_status']!='reviewed' or profile['ownership_status']!='declared_complete'):
        findings.append('Diligência reforçada sugerida: endereço compartilhado acompanhado de lacunas operacionais ou societárias. Não comprova empresa de fachada ou uso de interposta pessoa.')
    if address_key(profile['address']) is None:findings.append('Endereço insuficiente para comparação: logradouro, número, cidade e UF são necessários.')
    if not registry:findings.append('Sem consulta cadastral preservada: situação do CNPJ não foi verificada neste relatório.')
    elif str(registry['evidence'].get('situacao_cadastral'))!='2':findings.append('Consulta cadastral não informa situação ativa; examinar sua evidência e data.')
    if source and (today-date.fromisoformat(source['data_date'])).days>age_limit:findings.append('Base PEP excede a idade máxima escolhida pelo analista; cobertura pode estar desatualizada.')
    if source and source['kind']=='demo':findings.append('Base PEP inteiramente fictícia: resultado somente para demonstração.')
    if not source:findings.append('PEP não verificado por base externa ou importada.')
    return {'rule_version':'diligence-v1','kyc':kyc,'kyb_findings':findings,'address_matches':matches,
            'status':'Pendências para revisão' if findings or any(p['pending'] for p in kyc) else 'Conferências declaradas; revisão humana necessária',
            'limitations':['KYC documental informado pelo analista; validação de dígitos não autentica CPF. Sem consulta à Receita, biometria ou prova de vida.',
            'Beneficiários finais e participação são declarações documentais; não há reconstrução automática de cadeias societárias.',
            'Endereços são comparados somente entre os perfis mais recentes desta organização. Sem geocodificação, visita ou confirmação de ocupação. Não identifica empresa laranja de forma conclusiva.',
            'PEP: correspondências por CPF ou nome normalizado são candidatos. CPF mascarado, homônimos e divergências exigem análise humana. Ausência de correspondência não comprova ausência de exposição.',
            'A cobertura depende da base importada, sua origem e data. Não cobre automaticamente familiares, colaboradores, estrangeiros, sanções ou mídia adversa.',
            'Os períodos PEP são os informados pela fonte; datas ausentes ficam inconclusivas. O prazo de atualização escolhido é operacional, não uma regra legal.',
            'Condição de PEP não implica ilicitude. Nenhum resultado aprova ou rejeita automaticamente clientes.']}
