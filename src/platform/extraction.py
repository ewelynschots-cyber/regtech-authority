"""Sugestões conservadoras por página; nenhum resultado é confirmação contábil."""
import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from pypdf import PdfReader

VERSION = 'capital-text-v2'
MONEY = re.compile(r'R\$\s*((?:\d{1,3}(?:\.\d{3})+|\d+),\d{2})(?![\d,.])', re.I)
DATES = re.compile(r'\b(\d{2})/(\d{2})/(\d{4})\b')


def dfp_balances(text):
    """Formato DFP restrito: dois exercícios e conta 2.03.01, sem inferir atos."""
    flat = re.sub(r'\s+', ' ', text).strip()
    heading = re.search(r'DFs (Individuais|Consolidadas) / Balanço Patrimonial Passivo', flat)
    if not heading or '(Reais Mil)' not in flat:
        return []
    header = re.search(r'Último Exercício (\d{2}/\d{2}/\d{4}) Penúltimo Exercício (\d{2}/\d{2}/\d{4})', flat)
    number = r'(?:\d{1,3}(?:\.\d{3})+|\d+)'
    rows = list(re.finditer(r'\b2\.03\.01 Capital Social Realizado (' + number + r') (' + number + r')(?= 2\.03\.02\b)', flat))
    if not header or len(rows) != 1 or header.end() > rows[0].start():
        return []
    try:
        periods = [date(int(s[6:]), int(s[3:5]), int(s[:2])) for s in header.groups()]
    except ValueError:
        return []
    if periods[0] <= periods[1]:
        return []
    row = rows[0]
    balances = []
    for period, raw in zip(periods, row.groups()):
        value = Decimal(raw.replace('.', '')) * 1000
        if value > Decimal('999999999999.99'):
            return []
        balances.append({'capital': format(value, '.2f'), 'reporting_date': period.isoformat(),
                         'date_kind': 'accounting_balance', 'scope': heading[1],
                         'account': '2.03.01', 'source_value': raw, 'source_unit': 'Reais Mil',
                         'multiplier': 1000, 'excerpt': header[0] + ' | ' + row[0]})
    return balances


def suggestions_from_text(text):
    text = re.sub(r'\s+', ' ', text).strip()
    candidates = []
    seen = set()
    for anchor in re.finditer(r'\bcapital\s+social\b', text, re.I):
        # A janela curta é proposital; não supõe que o primeiro valor seja o capital final.
        start, end = max(0, anchor.start()-80), min(len(text), anchor.end()+350)
        for money in MONEY.finditer(text, anchor.end(), end):
            if money.start() in seen:
                continue
            seen.add(money.start())
            value = Decimal(money.group(1).replace('.', '').replace(',', '.'))
            if value > Decimal('999999999999.99'):
                continue
            excerpt = text[start:end]
            dates = []
            for match in DATES.finditer(excerpt):
                try:
                    day = date(int(match[3]), int(match[2]), int(match[1]))
                    dates.append(day.isoformat())
                except ValueError:
                    continue
            candidates.append({'index': len(candidates), 'capital': format(value, '.2f'),
                               'excerpt': excerpt, 'date_candidates': list(dict.fromkeys(dates)),
                               'warning': 'Confira se este valor é o capital social total após o ato; o trecho pode conter capital anterior, aporte ou valor de quotas. Datas próximas podem ser de assinatura ou registro, não de vigência.'})
            if len(candidates) >= 30:
                return candidates
    return candidates


def extract_page(content, page):
    reader = PdfReader(BytesIO(content), strict=True)
    if not 1 <= page <= len(reader.pages):
        raise ValueError('Página inexistente.')
    text = reader.pages[page-1].extract_text() or ''
    if len(text) > 100000:
        raise ValueError('Texto da página excede o limite de extração.')
    balances = dfp_balances(text)
    # Tabelas contábeis nunca viram sugestões de atos societários.
    is_balance_page = bool(re.search(r'Balanço\s+Patrimonial\s+Passivo', text, re.I))
    suggestions = [] if is_balance_page else suggestions_from_text(text)
    return {'rule_version': VERSION, 'page': page, 'operation': operation_candidates(text), 'suggestions': suggestions, 'accounting_balances': balances,
            'status': 'accounting_balances' if balances else 'suggestions' if suggestions else ('no_text' if not text.strip() else 'no_match'),
            'message': ('Saldos contábeis identificados. Confira unidade e colunas no original; as datas não são vigências de atos societários.' if balances else
                        'Confira cada valor no original e informe a data de vigência antes de usar.' if suggestions else
                        'Nenhum texto extraível nesta página. Use preenchimento manual; OCR não está disponível.' if not text.strip() else
                        'Nenhum valor reconhecido perto de “capital social”. Use preenchimento manual; isso não indica ausência de capital.'),
            'limitations': 'Extração local sem OCR. Reconhece texto com R$ e centavos e o formato DFP de dois exercícios, conta 2.03.01, em Reais Mil. Outros formatos exigem leitura manual. Saldos contábeis não comprovam datas de atos nem ausência de movimentos intermediários. Não verifica autenticidade.'}


def operation_candidates(text):
    from src.platform.domain import normalize_cnpj
    fields = {'contract': [], 'invoice': [], 'advance': [], 'benchmark': [], 'cnpj': [], 'dates': []}
    labels = {'contrato':'contract','fatura':'invoice','adiantamento':'advance','cotação':'benchmark'}
    for match in re.finditer(r'\b(contrato|fatura|adiantamento|cotação)\b[^\n$]{0,42}?(R\$\s*[\d.]+,\d{2})(?!\d)',text,re.I):
        value=MONEY.fullmatch(match[2])
        if value:
            fields[labels[match[1].lower()]].append(value[1].replace('.','').replace(',','.'))
    for token in re.findall(r'(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)',text):
        try:
            fields['cnpj'].append(normalize_cnpj(token))
        except ValueError:
            continue
    for match in DATES.finditer(text):
        try:
            fields['dates'].append(date(int(match[3]),int(match[2]),int(match[1])).isoformat())
        except ValueError:
            continue
    return {k:list(dict.fromkeys(v))[:30] for k,v in fields.items() if v}
