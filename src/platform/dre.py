"""DRE gerencial simplificada: valores informados, sem inferência de contas ausentes."""
import csv
import io
import re
from typing import Annotated
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIELDS = {
    'gross_revenue': 'Receita bruta', 'deductions': 'Deduções da receita',
    'costs': 'Custos', 'operating_expenses': 'Despesas operacionais',
    'other_income': 'Outras receitas', 'other_expenses': 'Outras despesas',
    'financial_income': 'Receitas financeiras', 'financial_expenses': 'Despesas financeiras',
    'income_taxes': 'IRPJ e CSLL',
}
Money = Annotated[Decimal, Field(ge=0, le=Decimal('999999999999.99'), max_digits=14, decimal_places=2, allow_inf_nan=False)]


class Period(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: date
    end: date
    gross_revenue: Money
    deductions: Money
    costs: Money
    operating_expenses: Money
    other_income: Money
    other_expenses: Money
    financial_income: Money
    financial_expenses: Money
    income_taxes: Money

    @model_validator(mode='after')
    def valid_dates(self):
        if self.end < self.start:
            raise ValueError('O fim do período deve ser igual ou posterior ao início.')
        if (self.end - self.start).days > 366:
            raise ValueError('Cada período pode abranger no máximo 367 dias.')
        return self


class DREInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reference: str = Field(min_length=3, max_length=200)
    notes: str = Field(default='', max_length=4000)
    periods: list[Period] = Field(min_length=1, max_length=2)
    # Texto original preservado como evidência; números editados são registrados à parte.
    source_csv: str | None = Field(default=None, max_length=20000)

    @model_validator(mode='after')
    def validate_input(self):
        self.reference = self.reference.strip()
        if len(self.reference) < 3:
            raise ValueError('Informe uma referência para a origem dos valores.')
        self.periods.sort(key=lambda p: p.start)
        if len(self.periods) == 2 and self.periods[0].end >= self.periods[1].start:
            raise ValueError('Os períodos não podem se sobrepor.')
        if self.source_csv is not None:
            try:
                parse_csv(self.source_csv)
            except csv.Error as exc:
                raise ValueError("CSV malformado.") from exc
        return self


class CSVInput(BaseModel):
    content: str = Field(max_length=20000, min_length=1)


def parse_csv(content):
    """Modelo explícito: delimitador ;, decimais com vírgula, sem milhares."""
    reader = csv.DictReader(io.StringIO(content.lstrip('\ufeff')), delimiter=';', strict=True)
    expected = ['start', 'end', *FIELDS]
    if reader.fieldnames != expected:
        raise ValueError('Use as colunas e a ordem do modelo CSV fornecido.')
    rows = list(reader)
    if not 1 <= len(rows) <= 2:
        raise ValueError('O CSV deve conter um ou dois períodos.')
    periods = []
    for row in rows:
        if None in row or any(v is None or not v.strip() for v in row.values()):
            raise ValueError('Preencha todas as células; use zero quando a conta não tiver valor.')
        values = {k: v.strip() for k, v in row.items()}
        for key in FIELDS:
            raw = values[key]
            if not re.fullmatch(r'\d+(?:[,.]\d{1,2})?', raw):
                raise ValueError('Valores devem ser positivos, sem separador de milhares, com até duas casas decimais.')
            values[key] = raw.replace(',', '.')
        periods.append(Period.model_validate(values))
    return periods


def template_csv():
    return ';'.join(['start', 'end', *FIELDS]) + '\n' + '2025-01-01;2025-12-31;' + ';'.join(['0'] * len(FIELDS)) + '\n'


def amount(value):
    return str(value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def percent(value, base):
    return amount(value / base * 100) if base > 0 else None


def analyze(data):
    results, findings = [], []
    for p in data.periods:
        net = p.gross_revenue - p.deductions
        gross = net - p.costs
        operating = gross - p.operating_expenses + p.other_income - p.other_expenses
        pretax = operating + p.financial_income - p.financial_expenses
        profit = pretax - p.income_taxes
        values = {'net_revenue': net, 'gross_profit': gross, 'operating_profit': operating,
                  'financial_result': p.financial_income - p.financial_expenses,
                  'pretax_profit': pretax, 'net_profit': profit}
        results.append({'start': p.start.isoformat(), 'end': p.end.isoformat(),
                        'values': {k: amount(v) for k, v in values.items()},
                        'margins': {'gross': percent(gross, net), 'operating': percent(operating, net), 'net': percent(profit, net)}})
        label = f'{p.start.isoformat()} a {p.end.isoformat()}'
        if net <= 0:
            findings.append(f'{label}: receita líquida não positiva; margens não calculadas.')
        if p.deductions > p.gross_revenue:
            findings.append(f'{label}: deduções maiores que a receita bruta; confira os valores.')
        if profit < 0:
            findings.append(f'{label}: prejuízo no período informado.')
    comparison = None
    if len(results) == 2:
        previous, current = results
        comparison = {}
        for key in current['values']:
            before, after = Decimal(previous['values'][key]), Decimal(current['values'][key])
            comparison[key] = {'difference': amount(after-before), 'change_percent': percent(after-before, before)}
        if (data.periods[0].end-data.periods[0].start).days != (data.periods[1].end-data.periods[1].start).days:
            findings.append('Os períodos têm durações diferentes; a comparação não foi anualizada.')
        if Decimal(current['values']['net_revenue']) < Decimal(previous['values']['net_revenue']):
            findings.append('A receita líquida diminuiu em relação ao período anterior.')
    return {'rule_version': 'dre-v1', 'currency': 'BRL', 'periods': results, 'comparison': comparison,
            'findings': findings or ['Não foram identificados os alertas aritméticos previstos nesta versão.'],
            'limitations': ['DRE gerencial simplificada baseada em valores fornecidos pelo usuário, sem verificação independente.',
                            'Use reais (BRL) e contas mutuamente exclusivas. Custos, despesas, deduções e tributos são informados positivos e subtraídos.',
                            'Outras receitas e despesas integram o resultado operacional neste modelo. Reclassifique a origem antes de preencher, se necessário.',
                            'Não calcula EBITDA, fluxo de caixa, liquidez, endividamento ou parecer de crédito.',
                            'Margens exigem receita líquida positiva. Variações percentuais exigem base anterior positiva; caso contrário são indisponíveis.',
                            'Comparações não ajustam inflação, sazonalidade ou diferenças de duração. A análise exige revisão humana.']}
