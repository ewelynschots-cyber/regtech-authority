"""Triagem documental de contratação. Heurísticas explícitas, sem probabilidade de fraude."""
from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import Field, field_validator, model_validator
from src.platform.diligence import Strict, Evidence
from src.platform.domain import normalize_cnpj
from src.platform.dre import Money, amount

def brl(value):
    return 'R$ '+format(Decimal(value), ',.2f').replace(',', '_').replace('.', ',').replace('_', '.')


VERSION = 'antifraud-v3'
CHECKS = {
    'operations': 'Capacidade operacional',
    'ownership': 'Controle societário e beneficiário final',
    'representative': 'Poderes do representante',
    'payment': 'Titularidade e instrução de pagamento',
}


class Check(Strict):
    status: Literal['pending', 'reviewed', 'inconsistent'] = 'pending'
    evidence: Evidence = Field(default_factory=Evidence)
    checked_on: date | None = None
    independent: bool = False

    @model_validator(mode='after')
    def supported(self):
        if self.checked_on and self.checked_on > date.today():
            raise ValueError('A data da conferência não pode estar no futuro.')
        if self.status != 'pending' and (not self.checked_on or len(self.evidence.reference) < 10):
            raise ValueError('Conferência ou inconsistência exige data e referência com pelo menos 10 caracteres.')
        if self.status == 'reviewed' and not self.evidence.document_id:
            raise ValueError('Conferência concluída exige PDF e página de suporte.')
        if self.independent and (not self.checked_on or not self.evidence.document_id or len(self.evidence.reference) < 10):
            raise ValueError('Fonte independente declarada exige data, PDF/página e referência.')
        return self


class Contract(Strict):
    purpose: str = Field(min_length=10, max_length=2000)
    value: Money
    advance: Money = Decimal('0')
    start: date
    end: date
    beneficiary_cnpj: str | None = Field(default=None, max_length=18)

    @field_validator('beneficiary_cnpj')
    @classmethod
    def beneficiary(cls, v):
        return normalize_cnpj(v) if v else None

    @model_validator(mode='after')
    def coherent(self):
        if self.value <= 0 or self.advance > self.value:
            raise ValueError('Valor do contrato deve ser positivo e adiantamento não pode superá-lo.')
        if self.end < self.start:
            raise ValueError('Fim do contrato deve ser igual ou posterior ao início.')
        return self


class AntifraudInput(Strict):
    contract: Contract
    ledger_csv: str = Field(default='',max_length=500000)
    ledger_document: str = Field(default='',max_length=100)
    nfe_xml: str = Field(default='',max_length=1000000)
    external_check: bool = Field(default=False,strict=True)
    extraction_id: str | None = Field(default=None,max_length=36)
    esc_operator: bool = False
    invoice_total: Money | None = None
    benchmark_total: Money | None = None
    issuer_denial: bool = False
    comparison_reference: str = Field(default='', max_length=500)

    @model_validator(mode='after')
    def comparison_supported(self):
        if self.invoice_total is not None or self.benchmark_total is not None or self.issuer_denial:
            if len(self.comparison_reference.strip()) < 10:
                raise ValueError('Indique as fontes da conferência em pelo menos 10 caracteres.')
        if self.benchmark_total == 0:
            raise ValueError('A referência de mercado deve ser positiva.')
        return self

    operations: Check = Field(default_factory=Check)
    ownership: Check = Field(default_factory=Check)
    representative: Check = Field(default_factory=Check)
    payment: Check = Field(default_factory=Check)
    diligence_id: str | None = Field(default=None, min_length=1, max_length=36)
    dre_id: str | None = Field(default=None, min_length=1, max_length=36)
    capital_id: str | None = Field(default=None, min_length=1, max_length=36)
    max_age_days: int = Field(default=365, ge=1, le=3650)
    notes: str = Field(default='', max_length=4000)


class AntifraudReview(Strict):
    decision: Literal['request_information', 'investigate', 'record_review']
    rationale: str = Field(min_length=10, max_length=4000)
    evidence_reference: str = Field(min_length=10, max_length=2000)



class FindingReview(Strict):
    status: Literal['pending', 'explained', 'investigate']
    rationale: str = Field(min_length=10, max_length=4000)
    evidence: Evidence = Field(default_factory=Evidence)
    expected_revision: int = Field(ge=0, strict=True)

    @model_validator(mode='after')
    def explanation_supported(self):
        if self.status == 'explained' and (not self.evidence.document_id or len(self.evidence.reference) < 10):
            raise ValueError('Sinal esclarecido exige PDF, página e referência com pelo menos 10 caracteres.')
        return self


def assess(data, company, sources, today, integrated=None):
    findings, coverage, financial = [], [], None

    def flag(code, category, title, observed, action, source):
        findings.append(dict(code=code, category=category, title=title, observed=observed,
                             action=action, source=source))

    for key, label in CHECKS.items():
        check = getattr(data, key)
        stale = bool(check.checked_on and (today-check.checked_on).days > data.max_age_days)
        coverage.append({'area': label, 'status': check.status, 'independent_declared': check.independent,
                         'stale': stale, 'checked_on': str(check.checked_on) if check.checked_on else None})
        if check.status == 'pending':
            flag(key+'_pending', 'gap', label+' pendente', 'Conferência não concluída.',
                 'Obter suporte e registrar a conferência.', key)
        elif check.status == 'inconsistent':
            flag(key+'_inconsistent', 'inconsistency', label+' com divergência declarada', check.evidence.reference,
                 'Esclarecer a divergência com fonte independente antes de concluir a diligência.', key)
        if check.status == 'reviewed' and not check.independent:
            flag(key+'_not_independent', 'gap', label+' sem confirmação independente',
                 'Há conferência documental, mas nenhuma fonte independente declarada.',
                 'Confirmar por canal independente e preservar o suporte.', key)
        if stale:
            flag(key+'_stale', 'gap', label+' com conferência antiga',
                 f'Data {check.checked_on}; limite operacional {data.max_age_days} dias.',
                 'Atualizar a conferência para esta contratação.', key)

    contract = data.contract
    if not contract.beneficiary_cnpj:
        flag('beneficiary_missing', 'gap', 'Destinatário do pagamento não informado',
             'CNPJ do beneficiário ausente.', 'Confirmar titularidade por canal independente.', 'contract')
    elif contract.beneficiary_cnpj != company['cnpj']:
        flag('beneficiary_differs', 'inconsistency', 'Pagamento indicado para outro CNPJ',
             f"Contratada {company['cnpj']}; beneficiário informado {contract.beneficiary_cnpj}.",
             'Documentar a relação e a justificativa; confirmar a instrução com representante autorizado por canal independente. Pode haver motivo legítimo.', 'contract')
    if contract.advance > 0:
        missing = [CHECKS[k] for k in ('operations', 'representative', 'payment')
                   if getattr(data, k).status != 'reviewed' or not getattr(data, k).independent
                   or (today-getattr(data, k).checked_on).days > data.max_age_days]
        if missing:
            flag('advance_without_checks', 'combined', 'Adiantamento com verificações incompletas',
                 f'Adiantamento {brl(contract.advance)}; pendências: '+', '.join(missing)+'.',
                 'Esclarecer as pendências e avaliar garantias e marcos de entrega antes de adiantar recursos.', 'contract')

    for key, label in [('diligence', 'Diligência'), ('dre', 'DRE'), ('capital', 'Histórico de capital')]:
        source = sources.get(key)
        coverage.append({'area': label, 'status': 'linked' if source else 'missing',
                         'report_id': source['id'] if source else None})
        if not source:
            flag(key+'_missing', 'gap', label+' não vinculada', 'Nenhum relatório selecionado.',
                 'Produzir e selecionar a análise pertinente; ausência de dados não significa ausência de risco.', key)
        elif (today-date.fromisoformat(source['created_at'][:10])).days > data.max_age_days:
            flag(key+'_stale', 'gap', label+' registrada há mais tempo que o limite escolhido',
                 source['created_at'], 'Reavaliar a atualidade das evidências.', key)

    diligence = sources.get('diligence')
    if diligence:
        evidence, result = diligence['input'], diligence['assessment']
        profile = evidence['profile_version']['input']['profile']
        gaps = profile['ownership_status'] != 'declared_complete' or profile['operations_status'] != 'reviewed'
        shared = [m for m in result['address_matches'] if m['match_type'] in ('same_unit', 'unit_unknown')]
        if shared and gaps:
            flag('address_with_documentary_gaps', 'combined', 'Endereço compartilhado e lacunas documentais',
                 f'{len(shared)} coincidência(s) de unidade ou complemento ausente, com operação ou controle societário pendente no perfil vinculado.',
                 'Confirmar ocupação, operação e controlador. Coworking ou escritório contábil pode explicar a coincidência.', 'diligence')
        if any(p['identity_status'] == 'inconsistent' for p in profile['persons']):
            flag('identity_inconsistent', 'inconsistency', 'Inconsistência de identidade declarada no perfil',
                 'Uma ou mais pessoas possuem identidade marcada como inconsistente.',
                 'Examinar os documentos e resolver a divergência de identidade.', 'diligence')
        if result['kyb_findings'] or any(p['pending'] for p in result['kyc']):
            flag('diligence_pending', 'gap', 'Diligência vinculada contém pendências',
                 'Examine achados e revisões no relatório vinculado; PEP não é evidência de fraude.',
                 'Conferir as pendências e eventuais esclarecimentos registrados.', 'diligence')
        registry = evidence.get('registry')
        if registry:
            situation = registry['evidence'].get('situacao_cadastral')
            if situation is None or str(situation) != '2':
                flag('registry_not_active', 'gap' if situation is None else 'inconsistency',
                     'Consulta cadastral não informa situação ativa', str(situation),
                     'Atualizar e examinar a consulta cadastral antes da contratação.', 'diligence.registry')
            if (today-date.fromisoformat(registry['created_at'][:10])).days > data.max_age_days:
                flag('registry_stale', 'gap', 'Consulta cadastral antiga', registry['created_at'],
                     'Atualizar a consulta; a data do relatório de diligência não atualiza a fonte.', 'diligence.registry')

    dre = sources.get('dre')
    if dre:
        result = dre['assessment']
        last = max(result['periods'], key=lambda p:p['end'])
        revenue, profit = Decimal(last['values']['net_revenue']), Decimal(last['values']['net_profit'])
        duration = (date.fromisoformat(last['end'])-date.fromisoformat(last['start'])).days+1
        scope = result.get('scope', 'Gerencial informado pelo usuário')
        comparable = result.get('currency') == 'BRL' and scope in ('Individuais', 'Gerencial informado pelo usuário') and 365 <= duration <= 366 and last['end'] <= today.isoformat()
        financial = {'dre_id': dre['id'], 'start': last['start'], 'end': last['end'], 'scope': scope,
                     'net_revenue': str(revenue), 'net_profit': str(profit),
                     'contract_to_revenue': amount(contract.value/revenue) if comparable and revenue > 0 else None,
                     'comparison_available': comparable and revenue > 0}
        if (today-date.fromisoformat(last['end'])).days > data.max_age_days:
            flag('dre_period_stale', 'gap', 'Período financeiro antigo', last['end'],
                 'Obter demonstração recente; salvar novamente uma DRE não atualiza seu período.', 'dre')
        if not comparable:
            flag('dre_not_comparable', 'gap', 'Comparação de porte indisponível',
                 f'Escopo {scope}; período {duration} dias; moeda {result.get("currency")}.',
                 'Usar DRE anual individual em reais com período encerrado. Não anualizamos nem atribuímos receita do grupo à contratada.', 'dre')
        elif revenue > 0 and contract.value > revenue:
            flag('contract_above_revenue', 'context', 'Contrato supera receita de um exercício',
                 f'Contrato {brl(contract.value)}; receita {brl(revenue)} ({last["start"]} a {last["end"]}).',
                 'Confirmar capacidade de entrega e prazo contratual. Contrato plurianual pode explicar a diferença; não é prova de fraude.', 'dre')
        if revenue <= 0:
            flag('nonpositive_revenue', 'context', 'Receita não positiva na DRE', brl(revenue),
                 'Examinar estágio da empresa e capacidade de executar o objeto.', 'dre')
        if profit < 0:
            flag('loss', 'context', 'Prejuízo no período', brl(profit),
                 'Examinar balanço, caixa e capacidade de execução. Prejuízo isolado não indica fraude.', 'dre')
        mismatches = [dict(period=p['end'], **r) for p in result['periods'] for r in p.get('reconciliation', []) if r['status']=='mismatch']
        if mismatches:
            flag('dre_mismatch', 'inconsistency', 'Subtotais da DRE não conciliam', mismatches,
                 'Solicitar explicação ou demonstração corrigida, preservando o original.', 'dre')

    capital = sources.get('capital')
    if capital:
        alerts = capital['assessment']['alerts']
        if any(a['code']=='origin_not_supported' for a in alerts):
            flag('capital_origin_missing', 'gap', 'Aumento de capital sem suporte informado', alerts,
                 'Obter atos societários e evidências de integralização.', 'capital')
        rapid_indices = {a.get('change_index') for a in alerts if a['code']=='rapid_increase'}
        unsupported_indices = {a.get('change_index') for a in alerts if a['code']=='origin_not_supported'}
        if rapid_indices & unsupported_indices:
            flag('rapid_capital_without_support', 'combined', 'Aumento rápido de capital com suporte pendente',
                 'O mesmo movimento acionou a regra de crescimento e a pendência de origem.',
                 'Conferir ato, integralização e justificativa econômica. O sinal não demonstra origem ilícita.', 'capital')
        if any(a['code']=='rapid_increase' for a in alerts):
            flag('capital_rapid', 'context', 'Aumento de capital acionou a regra configurada', alerts,
                 'Examinar os parâmetros e a justificativa econômica; capital não equivale a caixa.', 'capital')

    invoice, benchmark = data.invoice_total, data.benchmark_total
    ref = data.comparison_reference
    if invoice is not None and invoice != contract.value:
        flag('invoice_contract', 'inconsistency', 'Faturamento diverge do contrato',
             f'Faturado {brl(invoice)}, contratado {brl(contract.value)}. {ref}',
             'Conciliar parcelas, aditivos, tributos e período.', 'contract')
    if benchmark is not None:
        if invoice is None:
            flag('invoice_missing', 'gap', 'Faturamento ausente', ref,
                 'Obter o total faturado para comparar com o mercado.', 'contract')
        elif invoice != benchmark:
            direction = 'acima' if invoice > benchmark else 'abaixo'
            flag('invoice_high' if invoice > benchmark else 'invoice_low', 'context',
                 f'Faturamento {direction} da referência de mercado',
                 f'Faturado {brl(invoice)}, referência {brl(benchmark)}, diferença {brl(invoice-benchmark)}. {ref}',
                 'Verificar quantidades, frete, condições e preços independentes. Diferença isolada não prova fraude.', 'contract')
    if data.issuer_denial:
        flag('issuer_denial', 'inconsistency', 'Negativa de emissão informada pelo analista',
             ref, 'Preservar o original e confirmar a negativa por canal independente.', 'contract')
    identity = {'identity_inconsistent', 'registry_not_active', 'ownership_inconsistent'}
    if data.operations.status == 'inconsistent' and any(
            f['code'] in identity and f['category'] == 'inconsistency' for f in findings):
        flag('operational_substance', 'combined', 'Divergências operacionais e cadastrais',
             data.operations.evidence.reference,
             'Verificar existência operacional, beneficiário final e entregas com fontes independentes.', 'operations')

    if integrated:
        findings.extend(integrated['checks'])
    counts = {kind:sum(f['category']==kind for f in findings) for kind in ('inconsistency','combined','gap','context')}
    status = 'Divergências para esclarecer' if counts['inconsistency'] or counts['combined'] else 'Informações a complementar' if counts['gap'] else 'Revisão humana necessária'
    return {'integrated':integrated, 'esc_guidance': (
                'ESC declarada como operadora. Pessoa obrigada pela Lei 9.613/1998, art. 9º, parágrafo único, V '
                '(LC 167/2019, art. 11). Verificar recursos próprios, contraparte MEI, ME ou EPP e área de atuação '
                '(art. 1º). Confirmar norma setorial e prazos antes de decidir sobre comunicação.'
                if data.esc_operator else None),
            'rule_version': VERSION, 'status': status, 'counts': counts, 'coverage': coverage,
            'findings': findings, 'financial_context': financial,
            'limitations': [
                'Triagem documental de contratação; não detecta nem comprova fraude, empresa laranja ou esquema financeiro.',
                'Sem score probabilístico, certificação de segurança ou aprovação/rejeição automática. Ausência de sinais não comprova regularidade.',
                'Conferências e independência das fontes são declarações do analista. Hash preserva integridade, não autenticidade.',
                'Somente relatórios selecionados são usados, com suas versões e datas. Não há novas consultas externas ou monitoramento automático.',
                'DRE, capital, endereço compartilhado e condição PEP não comprovam fraude. Caixa, balanço e origem de recursos exigem exame adicional.',
                'Limite de idade é parâmetro operacional, sem validação estatística. Comparação contrato/receita não ajusta prazo contratual nem prova incapacidade.',
            ]}

