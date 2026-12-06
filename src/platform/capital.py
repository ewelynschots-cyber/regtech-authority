"""Triagem explicável de alterações declaradas de capital; não classifica fraude."""
from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from src.platform.dre import Money, amount, percent

class CapitalRecord(BaseModel):
    model_config = ConfigDict(extra='forbid')
    effective_date: date
    capital: Money
    reference: str = Field(min_length=3, max_length=500)
    excerpt: str = Field(min_length=10, max_length=4000)
    origin: Literal['unknown', 'cash', 'assets', 'profits', 'other'] = 'unknown'
    extraction_id: str | None = Field(default=None, max_length=36)
    suggestion_index: int | None = Field(default=None, ge=0, le=29)
    document_id: str | None = Field(default=None, max_length=36)
    page: int | None = Field(default=None, ge=1, le=300)
    origin_reference: str = Field(default='', max_length=1000)

    @model_validator(mode='after')
    def valid_record(self):
        if (self.extraction_id is None) != (self.suggestion_index is None) or (self.extraction_id and not self.document_id):
            raise ValueError('Sugestão exige extração e documento vinculados.')
        if (self.document_id is None) != (self.page is None):
            raise ValueError("Informe o documento e a página juntos.")
        self.reference = self.reference.strip()
        self.excerpt = self.excerpt.strip()
        self.origin_reference = self.origin_reference.strip()
        if len(self.reference) < 3 or len(self.excerpt) < 10:
            raise ValueError('Informe referência e trecho da evidência.')
        if self.effective_date > date.today():
            raise ValueError('A data de vigência não pode estar no futuro.')
        return self

class CapitalInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=3, max_length=200)
    records: list[CapitalRecord] = Field(min_length=2, max_length=20)
    dre_id: str | None = Field(default=None, max_length=36)
    notes: str = Field(default='', max_length=4000)
    missing_documents: str = Field(default='', max_length=4000)
    minimum_increase: Money = Decimal('100000')
    minimum_percent: Money = Decimal('100')
    maximum_days: int = Field(default=90, ge=1, le=3650)

    @model_validator(mode='after')
    def validate_records(self):
        self.title = self.title.strip()
        if len(self.title) < 3:
            raise ValueError('Informe um título.')
        self.records.sort(key=lambda r: r.effective_date)
        if len({r.effective_date for r in self.records}) != len(self.records):
            raise ValueError('Use datas de vigência distintas para cada registro.')
        return self

class CapitalReview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['request_documents', 'explained', 'investigate']
    rationale: str = Field(min_length=10, max_length=4000)

    @model_validator(mode='after')
    def valid_reason(self):
        self.rationale = self.rationale.strip()
        if len(self.rationale) < 10:
            raise ValueError('Justifique a revisão.')
        return self


def analyze_capital(data, dre=None):
    changes, alerts = [], []
    for index, (before, after) in enumerate(zip(data.records, data.records[1:])):
        difference = after.capital - before.capital
        days = (after.effective_date-before.effective_date).days
        growth = percent(difference, before.capital)
        change = {'from_date': str(before.effective_date), 'to_date': str(after.effective_date),
                  'before': amount(before.capital), 'after': amount(after.capital),
                  'difference': amount(difference), 'days': days, 'growth_percent': growth,
                  'evidence_indices': [index, index+1]}
        changes.append(change)
        if difference <= 0:
            continue
        if days <= data.maximum_days and difference >= data.minimum_increase and (before.capital == 0 or difference/before.capital*100 >= data.minimum_percent):
            alerts.append({'code': 'rapid_increase', 'change_index': index,
                           'message': 'Aumento atende aos parâmetros de triagem escolhidos. Conferir ato societário, forma de integralização e justificativa econômica.'})
        if after.origin == 'unknown' or not after.origin_reference:
            alerts.append({'code': 'origin_not_supported', 'change_index': index,
                           'message': 'A origem ou a referência de suporte do aumento não foi informada. Solicitar esclarecimentos e documentos.'})
    context = None
    if dre:
        last = dre['assessment']['periods'][-1]
        net = Decimal(last['values']['net_revenue'])
        latest = data.records[-1]
        context = {'dre_id': dre['id'], 'reference': dre['input']['reference'],
                   'start': last['start'], 'end': last['end'], 'net_revenue': amount(net),
                   'net_profit': last['values']['net_profit'],
                   'latest_capital_to_revenue': amount(latest.capital/net) if net > 0 else None,
                   'capital_date_within_period': last['start'] <= str(latest.effective_date) <= last['end']}
    return {'rule_version': 'capital-v2', 'changes': changes, 'alerts': alerts, 'dre_context': context,
            'status': 'Revisão necessária' if alerts else 'Sem acionamento das regras configuradas',
            'limitations': [
                'Alertas são pedidos de diligência; não comprovam empresa de fachada, uso de interpostas pessoas ou ilicitude. Ausência de alertas não atesta regularidade.',
                'Parâmetros são heurísticas de triagem escolhidas pelo usuário, sem limiar legal ou validação estatística. Os padrões iniciais são apenas ilustrativos.',
                'Datas devem ser de vigência dos atos, não datas de consulta. O histórico fornecido pode ser incompleto; não há busca automática de alterações societárias.',
                'Referências e trechos são declarações do usuário. PDFs vinculados são preservados, mas não autenticados. Referências sem vínculo continuam sendo apenas declarações; hashes verificam integridade, não veracidade.',
                'Capital social não é receita nem saldo de caixa. Aumentos podem envolver bens ou capitalização de lucros, sem entrada de dinheiro.',
                'A DRE vinculada serve como contexto. A razão capital/receita compara um estoque com um fluxo, não demonstra origem de recursos e não aciona regra de suspeita.',
                'Balanço, DMPL, beneficiários finais e comprovação de integralização ainda exigem exame documental pelo analista.']}
