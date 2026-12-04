"""Triagem documental de recebíveis e emissores; sem consulta externa ou aprovação."""
import csv
import io
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Literal, Annotated
from pydantic import Field, StringConstraints, model_validator, field_validator
from src.platform.diligence import Strict, Evidence
from src.platform.antifraud import Check
from src.platform.dre import Money
from src.platform.domain import normalize_cnpj

Rate = Annotated[Decimal, Field(ge=0, le=1000, max_digits=8, decimal_places=4, allow_inf_nan=False)]
SignedMoney = Annotated[Decimal, Field(ge=-999999999999.99, le=999999999999.99, max_digits=14, decimal_places=2, allow_inf_nan=False)]
BankMoney = Annotated[Decimal, Field(ge=0, le=Decimal('999999999999999.99'), max_digits=17, decimal_places=2, allow_inf_nan=False)]
SignedBankMoney = Annotated[Decimal, Field(ge=Decimal('-999999999999999.99'), le=Decimal('999999999999999.99'), max_digits=17, decimal_places=2, allow_inf_nan=False)]

class Receivable(Strict):
    identifier: str = Field(min_length=1, max_length=120)
    installment: str = Field(default='1', min_length=1, max_length=40)
    debtor_cnpj: str
    amount: Money
    issued_on: date
    due_on: date
    document_amount: Money | None = None
    evidence: Evidence = Field(default_factory=Evidence)
    existence: Check = Field(default_factory=Check)
    ownership: Check = Field(default_factory=Check)
    assignment_reference: str = Field(default='', max_length=2000)
    settlement: Literal['open', 'paid', 'disputed'] = 'open'

    @field_validator('debtor_cnpj')
    @classmethod
    def cnpj(cls, v): return normalize_cnpj(v)

    @model_validator(mode='after')
    def coherent(self):
        if self.amount <= 0 or self.due_on < self.issued_on or self.issued_on > date.today():
            raise ValueError('Valor deve ser positivo; emissão não futura e vencimento igual ou posterior à emissão.')
        return self

class BackingInput(Strict):
    public_source_id: str | None = Field(default=None, max_length=36)
    fund_name: str = Field(min_length=2, max_length=200)
    fund_cnpj: str
    share_class: str = Field(min_length=1, max_length=200)
    portfolio_reference: str = Field(min_length=3, max_length=200)
    as_of: date
    receivables: list[Receivable] = Field(min_length=1, max_length=200)
    max_evidence_age_days: int = Field(default=180, ge=1, le=3650)
    notes: str = Field(default='', max_length=4000)
    original_csv: Annotated[str, StringConstraints(strip_whitespace=False, max_length=100000)] | None = None

    @field_validator('original_csv')
    @classmethod
    def valid_csv(cls,v):
        if v is not None:parse_backing_csv(v)
        return v

    @field_validator('fund_cnpj')
    @classmethod
    def cnpj(cls, v): return normalize_cnpj(v)

    @model_validator(mode='after')
    def coherent(self):
        if self.as_of > date.today() or any(r.issued_on > self.as_of for r in self.receivables):
            raise ValueError('Data-base não futura e igual ou posterior às emissões.')
        return self

CSV_COLUMNS=['identifier','installment','debtor_cnpj','amount','issued_on','due_on','document_amount','assignment_reference','settlement']
CSV_TEMPLATE=';'.join(CSV_COLUMNS)+'\n'

def parse_backing_csv(content):
    if len(content.encode('utf-8'))>100000:raise ValueError('CSV deve ter até 100 KB.')
    try:
        reader=csv.DictReader(io.StringIO(content.lstrip('\ufeff')),delimiter=';',strict=True)
        if reader.fieldnames!=CSV_COLUMNS:raise ValueError('Colunas devem seguir o modelo CSV de recebíveis.')
        result=[]
        for row in reader:
            if len(result)>=200 or None in row or any(v is None for v in row.values()):raise ValueError('CSV inválido ou com mais de 200 títulos.')
            for key in ('amount','document_amount'):row[key]=row[key].strip().replace(',','.') if row[key].strip() else None
            result.append(Receivable.model_validate(row).model_dump(mode='json'))
        if not result:raise ValueError('CSV não contém recebíveis.')
        return result
    except csv.Error as exc:raise ValueError('CSV malformado.') from exc

class FGCEstimate(Strict):
    investor_type: Literal['individual','nonfinancial_company']
    eligible_aggregate_balance_brl: Money
    guarantees_received_last_four_years_brl: Money
    reference: str = Field(min_length=10, max_length=2000)
    conditions_confirmed: Literal[True]

class Offer(Strict):
    reference: str = Field(min_length=3, max_length=300)
    observed_on: date
    cdi_percent: Rate
    term_days: int = Field(ge=1, le=36500)
    liquidity: Literal['daily', 'maturity']
    promotional: bool = False
    minimum_investment: Money = Decimal('0')
    maximum_investment: Money | None = None
    evidence: Evidence = Field(default_factory=Evidence)

    @model_validator(mode='after')
    def coherent(self):
        if self.observed_on > date.today(): raise ValueError('Data de oferta não pode ser futura.')
        if self.maximum_investment is not None and self.maximum_investment < self.minimum_investment:
            raise ValueError('Limite máximo menor que mínimo.')
        return self

class PeerOffer(Offer):
    issuer_cnpj: str

    @field_validator('issuer_cnpj')
    @classmethod
    def cnpj(cls, v): return normalize_cnpj(v)

class FinancialPeriod(Strict):
    as_of: date
    reference: str = Field(min_length=10, max_length=2000)
    evidence: Evidence = Field(default_factory=Evidence)
    deposits: BankMoney | None = None
    equity: SignedBankMoney | None = None
    net_income: SignedBankMoney | None = None
    capital_ratio_percent: Rate | None = None
    problem_assets_percent: Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4, allow_inf_nan=False)] | None = None

    @model_validator(mode='after')
    def coherent(self):
        if self.as_of > date.today(): raise ValueError('Data-base financeira não pode ser futura.')
        return self

class IssuerInput(Strict):
    public_source_id: str | None = Field(default=None, max_length=36)
    fgc: FGCEstimate | None = None
    conglomerate: str = Field(min_length=2, max_length=200)
    offer: Offer
    peers: list[PeerOffer] = Field(default_factory=list, max_length=100)
    periods: list[FinancialPeriod] = Field(default_factory=list, max_length=2)
    investment_brl: Money
    financial_scope: str = Field(min_length=3, max_length=300)
    exposure_brl: Money
    exposure_reference: str = Field(min_length=10, max_length=2000)
    exposure_limit_brl: Money
    rate_gap_pp: Rate = Decimal('10')
    peer_window_days: int = Field(default=7, ge=0, le=30)
    max_financial_age_days: int = Field(default=180, ge=1, le=3650)
    notes: str = Field(default='', max_length=4000)

    @model_validator(mode='after')
    def coherent(self):
        if len({p.as_of for p in self.periods}) != len(self.periods):
            raise ValueError('Períodos financeiros devem ter datas-base distintas.')
        if self.investment_brl <= 0 or self.exposure_brl < self.investment_brl or self.exposure_brl <= 0 or self.exposure_limit_brl <= 0 or self.rate_gap_pp <= 0:
            raise ValueError('Exposição, limite e diferença de taxa devem ser positivos.')
        return self

class FinancialFindingReview(Strict):
    status: Literal['pending', 'explained', 'investigate']
    expected_revision: int = Field(ge=0, strict=True)
    rationale: str = Field(min_length=10, max_length=4000)
    evidence: Evidence = Field(default_factory=Evidence)

    @field_validator('rationale')
    @classmethod
    def meaningful(cls, value):
        if len(value.strip()) < 10:
            raise ValueError('Informe uma justificativa com pelo menos 10 caracteres úteis.')
        return value.strip()

    @model_validator(mode='after')
    def supported(self):
        if self.status == 'explained' and (not self.evidence.document_id or len(self.evidence.reference.strip()) < 10):
            raise ValueError('Esclarecimento exige PDF, página e referência com pelo menos 10 caracteres.')
        return self


class FinancialReview(Strict):
    decision: Literal['request_information', 'investigate', 'record_review']
    rationale: str = Field(min_length=10, max_length=4000)
    evidence_reference: str = Field(min_length=10, max_length=2000)

    @field_validator('rationale', 'evidence_reference')
    @classmethod
    def meaningful(cls, v):
        v=v.strip()
        if len(v)<10: raise ValueError('Informe pelo menos 10 caracteres úteis.')
        return v


def evidence_refs(data):
    if isinstance(data, BackingInput):
        return [ref for r in data.receivables for ref in (r.evidence,r.existence.evidence,r.ownership.evidence)]
    return [data.offer.evidence,*[p.evidence for p in data.peers],*[p.evidence for p in data.periods]]


def assess_backing(data, company, today):
    findings=[]; rows=[]; seen={}; total=Decimal('0'); supported=Decimal('0')
    def add(code, item, message): findings.append({'code':code,'item':item,'message':message})
    for i,r in enumerate(data.receivables):
        total+=r.amount
        key=(r.debtor_cnpj,r.identifier.strip().casefold(),r.installment.strip().casefold())
        duplicate=key in seen
        if duplicate: add('possible_duplicate',i,f'Título/parcela repetido na carteira; comparar com item {seen[key]+1}.')
        seen[key]=i
        good=not duplicate and r.settlement!='disputed'
        if not r.evidence.document_id:
            add('backing_missing',i,'PDF de lastro não vinculado.');good=False
        if r.document_amount is None:
            add('document_amount_missing',i,'Valor documental não informado.');good=False
        elif r.document_amount != r.amount:
            add('amount_mismatch',i,'Valor do título diverge do valor documental informado.');good=False
        if not r.assignment_reference.strip():
            add('assignment_missing',i,'Referência da cessão ausente.');good=False
        for name in ('existence','ownership'):
            check=getattr(r,name)
            if check.status!='reviewed' or not check.independent:
                add(name+'_unconfirmed',i,'Existência' if name=='existence' else 'Titularidade')
                findings[-1]['message']+=' sem conferência independente declarada e documentada.';good=False
            if check.checked_on and (today-check.checked_on).days>data.max_evidence_age_days:
                add(name+'_stale',i,'Conferência ultrapassa idade operacional configurada.');good=False
        if r.settlement=='disputed': add('disputed',i,'Crédito informado como contestado.')
        if r.settlement=='paid': add('paid_in_portfolio',i,'Crédito informado como liquidado; conciliar permanência na carteira.');good=False
        elif r.due_on<data.as_of: add('overdue',i,'Crédito em aberto vencido na data-base.')
        if good: supported+=r.amount
        rows.append({'item':i,'identifier':r.identifier,'documentary_checks_complete':good})
    # Duplicidade impede contar também a primeira ocorrência como suporte completo.
    duplicate_keys={k for k in seen if sum((r.debtor_cnpj,r.identifier.strip().casefold(),r.installment.strip().casefold())==k for r in data.receivables)>1}
    for row,r in zip(rows,data.receivables):
        if (r.debtor_cnpj,r.identifier.strip().casefold(),r.installment.strip().casefold()) in duplicate_keys and row['documentary_checks_complete']:
            row['documentary_checks_complete']=False;supported-=r.amount
    return {'rule_version':'backing-v1','status':'Revisão humana necessária','findings':findings,'items':rows,
            'total_brl':str(total),'documentary_checks_complete_brl':str(supported),'incomplete_brl':str(total-supported),
            'limitations':['Conferências e valores são declarações do analista; não autenticam o crédito.',
            'Duplicidade limitada à carteira enviada; sem registradoras, devedores ou busca entre organizações.',
            'Não confirma exigibilidade jurídica, nem substitui gestor, administrador, registradora ou custodiante.',
            'Parâmetro de idade é operacional, sem validação estatística ou prazo legal.']}


def assess_issuer(data, company, today):
    findings=[]
    def add(code,message):findings.append({'code':code,'message':message})
    o=data.offer
    candidates={}
    for p in data.peers:
        if (p.issuer_cnpj!=company['cnpj'] and p.term_days==o.term_days and p.liquidity==o.liquidity
            and p.promotional==o.promotional and abs((p.observed_on-o.observed_on).days)<=data.peer_window_days
            and p.minimum_investment<=data.investment_brl and (p.maximum_investment is None or data.investment_brl<=p.maximum_investment)):
            candidates.setdefault(p.issuer_cnpj,[]).append(p)
    # Um voto por emissor: mediana interna impede peso artificial por repetição.
    rates=[median([p.cdi_percent for p in ps]) for ps in candidates.values()]
    benchmark=median(rates) if len(rates)>=3 else None
    gap=o.cdi_percent-benchmark if benchmark is not None else None
    if benchmark is None:add('comparables_insufficient','Menos de três emissores externos comparáveis; comparação de taxa indisponível.')
    elif gap>=data.rate_gap_pp:add('rate_outlier','Taxa excede a mediana comparável pela diferença operacional configurada; não prova fraude.')
    if (today-o.observed_on).days>data.peer_window_days:add('offer_stale','Oferta ultrapassa janela temporal configurada; confirmar vigência.')
    if any(not p.evidence.document_id for ps in candidates.values() for p in ps):add('peer_support_missing','Ofertas comparáveis sem PDF; referências não autenticadas.')
    if not o.evidence.document_id:add('offer_support_missing','Oferta sem PDF de suporte vinculado.')
    if not o.minimum_investment<=data.investment_brl or (o.maximum_investment is not None and data.investment_brl>o.maximum_investment):
        add('offer_amount_ineligible','Exposição informada fora dos limites da oferta; taxa pode não ser aplicável.')
    if data.exposure_brl>data.exposure_limit_brl:add('exposure_limit','Exposição declarada ao conglomerado excede limite interno informado.')
    periods=sorted(data.periods,key=lambda p:p.as_of)
    if any(not p.evidence.document_id for p in periods):add('financial_support_missing','Dados financeiros sem PDF de suporte vinculado.')
    changes={}
    if not periods:add('financial_missing','Sem dados financeiros; saúde financeira não verificada.')
    else:
        latest=periods[-1]
        if (today-latest.as_of).days>data.max_financial_age_days:add('financial_stale','Data-base financeira ultrapassa idade operacional configurada.')
        for field in ('deposits','equity','net_income','capital_ratio_percent','problem_assets_percent'):
            if getattr(latest,field) is None:add(field+'_missing','Indicador ausente: '+field)
        if latest.equity is not None and latest.equity<=0:add('nonpositive_equity','Patrimônio líquido informado não positivo.')
        if latest.net_income is not None and latest.net_income<0:add('loss','Resultado informado negativo; examinar duração e referência contábil.')
        if len(periods)==2:
            previous=periods[0]
            for field in ('deposits','equity','capital_ratio_percent','problem_assets_percent'):
                before,after=getattr(previous,field),getattr(latest,field)
                if before is not None and after is not None:changes[field]=str(after-before)
            if Decimal(changes.get('deposits','0'))>0 and Decimal(changes.get('equity','0'))<0:
                add('funding_equity_divergence','Depósitos cresceram com redução do patrimônio; aprofundar análise, sem inferência de causalidade.')
            if Decimal(changes.get('capital_ratio_percent','0'))<0:add('capital_ratio_decline','Índice de capital informado caiu; não houve comparação com requisito regulatório individual.')
            if Decimal(changes.get('problem_assets_percent','0'))>0:add('asset_quality_decline','Percentual informado de ativos problemáticos aumentou.')
        else:add('history_missing','Apenas uma data-base; evolução financeira indisponível.')
    return {'rule_version':'issuer-v1','status':'Revisão humana necessária','findings':findings,
            'comparable_issuers':len(rates),'benchmark_cdi_percent':str(benchmark) if benchmark is not None else None,
            'gap_percentage_points_of_cdi':str(gap) if gap is not None else None,'financial_changes':changes,
            'fgc':estimate_fgc(data.fgc),
            'limitations':['Taxa de 140% do CDI isoladamente não demonstra fraude ou insolvência.',
            'Dados confirmados pelo analista; consulta IFData opcional preservada quando vinculada. Sem integração com ofertas, FGC ou contas bancárias.',
            'Não calcula liquidez diária, dependência de rolagem ou probabilidade de quebra.',
            'Resultados de períodos distintos não são comparados; indicadores devem ter mesmo escopo e critério contábil.',
            'Limites internos e diferença de taxa são parâmetros operacionais, não requisitos regulatórios.']}


def estimate_fgc(data):
    if data is None:return {'status':'Não calculado: elegibilidade, saldo agregado, juros e histórico de garantias não verificados'}
    remaining=max(Decimal('0'),Decimal('1000000')-data.guarantees_received_last_four_years_brl)
    estimated=min(Decimal('250000'),data.eligible_aggregate_balance_brl,remaining)
    return {'status':'Estimativa condicionada às declarações do analista e às regras do FGC; não garante pagamento',
        'eligible_aggregate_balance_brl':str(data.eligible_aggregate_balance_brl),'estimated_aggregate_coverage_brl':str(estimated),
        'eligible_balance_above_estimate_brl':str(data.eligible_aggregate_balance_brl-estimated),
        'remaining_four_year_ceiling_brl':str(remaining),'reference':data.reference,
        'source':'https://www.fgc.org.br/sobre-garantia-fgc',
        'limitations':'Somatório por titular e conglomerado, incluindo juros e outros produtos elegíveis. Histórico de quatro anos declarado; não valida eventos nem atribui cobertura a uma aplicação específica. Não cobre cotas de fundos.'}
