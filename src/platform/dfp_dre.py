"""DRE DFP de dois exercícios: sinais e contas preservados, sem inferir ausências."""
import re
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from src.platform.dre import amount, percent

VERSION = 'dre-dfp-text-v1'
REQUIRED = {f'3.{i:02}' for i in range(1, 10)} | {'3.11'}
SELECTED = REQUIRED | {'3.10', '3.06.01', '3.06.02', '3.08.01', '3.08.02', '3.11.01', '3.11.02'}
NUMBER = r'-?(?:\d{1,3}(?:\.\d{3})+|\d+)'
LIMITATIONS = [
    'Leitura local de uma página DFP com dois exercícios e unidade Reais Mil. Sem OCR ou autenticação do documento.',
    'Valores em reais com o sinal original. A conta 3.01 permanece receita de vendas; não é convertida em receita bruta.',
    'Conciliações somam apenas as contas indicadas em cada fórmula, sem duplicar subtotais e seus detalhamentos.',
    'Conta ausente não equivale a zero. Uma conciliação sem todas as contas fica indisponível.',
    'Margens usam os saldos confirmados e receita de vendas positiva. Variações percentuais exigem base anterior positiva.',
    'Resultado antes do financeiro inclui as contas publicadas, inclusive equivalência patrimonial. Não é EBITDA nem parecer de crédito.',
]
SignedMoney = Annotated[Decimal, Field(ge=Decimal('-999999999999.99'), le=Decimal('999999999999.99'), max_digits=14, decimal_places=2, allow_inf_nan=False)]


class DFPConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    extraction_id: str = Field(min_length=1, max_length=36)
    reference: str = Field(min_length=3, max_length=200)
    notes: str = Field(default='', max_length=4000)
    confirmed: bool = Field(strict=True)
    # Mesma ordem das colunas extraídas; datas e escopo vêm exclusivamente da evidência.
    values: list[dict[str, SignedMoney]] = Field(min_length=2, max_length=2)


def parse_dfp_dre(text):
    lines = [re.sub(r'\s+', ' ', line).strip() for line in text.splitlines() if line.strip()]
    flat = ' '.join(lines)
    headings = re.findall(r'DFs (Individuais|Consolidadas) / Demonstração do Resultado(?= \(Reais Mil\))', flat)
    if len(headings) != 1 or len(re.findall(r'DFs (?:Individuais|Consolidadas) /', flat)) != 1:
        raise ValueError('Página fora do formato DFP de DRE em Reais Mil ou com escopos ambíguos.')
    day = r'(\d{2}/\d{2}/\d{4})'
    headers = list(re.finditer(r'Último Exercício '+day+r' à '+day+r' Penúltimo Exercício '+day+r' à '+day, flat))
    if len(headers) != 1:
        raise ValueError('Não foi possível identificar exatamente dois períodos completos.')
    dates = [datetime.strptime(s, '%d/%m/%Y').date() for s in headers[0].groups()]
    periods = [{'start': dates[i].isoformat(), 'end': dates[i+1].isoformat(),
                'column': 'Último Exercício' if i == 0 else 'Penúltimo Exercício'} for i in (0, 2)]
    if any(not 0 <= (dates[i+1]-dates[i]).days <= 366 for i in (0, 2)) or dates[3] >= dates[0]:
        raise ValueError('Períodos inválidos, sobrepostos ou fora de ordem.')
    # Códigos em linha própria evitam confundir valores monetários com códigos de conta.
    positions = [(i, line) for i, line in enumerate(lines) if re.fullmatch(r'3\.\d{2}(?:\.\d{2})*', line)]
    if not positions or len({code for _, code in positions}) != len(positions):
        raise ValueError('Contas ausentes ou duplicadas na página.')
    if ' '.join(lines[:positions[0][0]]) != flat[:flat.index(' '+positions[0][1]+' ')].strip():
        raise ValueError('Estrutura de contas ambígua.')
    if headers[0].end() > len(' '.join(lines[:positions[0][0]])):
        raise ValueError('Cabeçalho fora da posição esperada.')
    rows = []
    for index, (start, code) in enumerate(positions):
        if code not in SELECTED:
            continue
        end = positions[index+1][0] if index+1 < len(positions) else len(lines)
        block = lines[start+1:end]
        # O rodapé é permitido apenas depois de todos os valores da última conta.
        block = block[:next((i for i, line in enumerate(block) if line.startswith('PÁGINA:')), len(block))]
        if len(block) < 3 or not all(re.fullmatch(NUMBER, value) for value in block[-2:]):
            raise ValueError('Conta '+code+' sem dois valores inteiros inequívocos.')
        label = ' '.join(block[:-2])
        if len(label) > 300 or not re.search(r'[A-Za-zÀ-ÿ]', label) or any(re.fullmatch(NUMBER, s) for s in block[:-2]):
            raise ValueError('Descrição ou número de colunas ambíguos na conta '+code+'.')
        values = [Decimal(value.replace('.', '')) * 1000 for value in block[-2:]]
        if any(abs(value) > Decimal('999999999999.99') for value in values):
            raise ValueError('Valor fora do limite de análise.')
        rows.append({'account': code, 'label': label, 'source_values': block[-2:],
                     'values': [amount(v) for v in values], 'excerpt': ' | '.join([code, *block])})
    missing = REQUIRED - {row['account'] for row in rows}
    if missing:
        raise ValueError('Contas essenciais ausentes nesta página: '+', '.join(sorted(missing))+'.')
    return {'scope': headings[0], 'source_unit': 'Reais Mil', 'multiplier': 1000,
            'periods': periods, 'rows': rows}


def extract_dre_page(content, page):
    reader = PdfReader(BytesIO(content), strict=True)
    if not 1 <= page <= len(reader.pages):
        raise ValueError('Página inexistente.')
    text = reader.pages[page-1].extract_text() or ''
    if len(text) > 100000:
        raise ValueError('Texto da página excede o limite de extração.')
    result = {'kind': 'dfp_dre', 'rule_version': VERSION, 'page': page, 'limitations': LIMITATIONS, 'suggestions': []}
    try:
        table = parse_dfp_dre(text)
    except ValueError as exc:
        return result | {'status': 'no_match' if text.strip() else 'no_text',
                         'message': str(exc) if text.strip() else 'Página sem texto selecionável; OCR não disponível.'}
    values = [{row['account']: Decimal(row['values'][i]) for row in table['rows']} for i in range(2)]
    return result | table | {'status': 'ready', 'preview': analyze_dfp(table, values),
                            'message': 'Confira empresa, escopo, períodos, sinais e valores no PDF antes de salvar.'}


def analyze_dfp(source, values):
    formulas = {'3.03': ['3.01', '3.02'], '3.05': ['3.03', '3.04'],
                '3.06': ['3.06.01', '3.06.02'], '3.07': ['3.05', '3.06'],
                '3.08': ['3.08.01', '3.08.02'], '3.09': ['3.07', '3.08'],
                '3.11': ['3.09', '3.10']}
    if source['scope'] == 'Consolidadas':
        formulas['attribution'] = ['3.11.01', '3.11.02']
    metrics = {'net_revenue': '3.01', 'gross_profit': '3.03', 'operating_profit': '3.05',
               'financial_result': '3.06', 'pretax_profit': '3.07', 'net_profit': '3.11'}
    periods, findings = [], []
    for period, accounts in sorted(zip(source['periods'], values), key=lambda pair: pair[0]['start']):
        checks = []
        for target, terms in formulas.items():
            reported = accounts['3.11' if target == 'attribution' else target]
            absent = [code for code in terms if code not in accounts]
            calculated = None if absent else sum((accounts[c] for c in terms), Decimal(0))
            difference = None if calculated is None else reported-calculated
            status = 'unavailable' if absent else 'match' if difference == 0 else 'mismatch'
            checks.append({'account': '3.11' if target == 'attribution' else target,
                           'formula': ' + '.join(terms), 'reported': amount(reported),
                           'calculated': None if calculated is None else amount(calculated),
                           'difference': None if difference is None else amount(difference), 'status': status, 'missing': absent})
            if status != 'match':
                findings.append(period['end']+': conciliação '+('atribuição do resultado' if target == 'attribution' else target)+
                                (' indisponível; falta '+', '.join(absent)+'.' if absent else ' diverge em R$ '+amount(difference)+'.'))
        v = {key: amount(accounts[code]) for key, code in metrics.items()}
        base = accounts['3.01']
        periods.append(period | {'values': v, 'reconciliation': checks,
                                 'margins': {'gross': percent(accounts['3.03'], base), 'operating': percent(accounts['3.05'], base), 'net': percent(accounts['3.11'], base)}})
        if base <= 0:
            findings.append(period['end']+': receita não positiva; margens indisponíveis.')
        if accounts['3.11'] < 0:
            findings.append(period['end']+': prejuízo no período.')
    previous, current = periods
    comparison = {}
    for key in metrics:
        before, after = Decimal(previous['values'][key]), Decimal(current['values'][key])
        comparison[key] = {'difference': amount(after-before), 'change_percent': percent(after-before, before)}
    durations = [(datetime.fromisoformat(p['end'])-datetime.fromisoformat(p['start'])).days for p in periods]
    if durations[0] != durations[1]:
        findings.append('Durações diferentes; comparação não anualizada.')
    return {'rule_version': 'dre-dfp-v1', 'currency': 'BRL', 'scope': source['scope'],
            'periods': periods, 'comparison': comparison, 'findings': findings or ['Conciliações previstas sem divergência.'],
            'limitations': LIMITATIONS, 'value_basis': 'confirmed_published_accounts'}
