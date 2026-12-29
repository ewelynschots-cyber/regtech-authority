import unittest
from datetime import date
from src.platform.antifraud import AntifraudInput, assess


class TestEconomicReview(unittest.TestCase):
    def review(self, **fields):
        fields.setdefault('comparison_reference', 'Cotação e nota fiscal de teste')
        data = AntifraudInput(contract=dict(purpose='Serviços de teste', value='100',
                              start='2026-01-01', end='2026-01-31'), **fields)
        result = assess(data, {'cnpj':'11222333000181'}, {}, date.today())
        return {f['code'] for f in result['findings']}, result['esc_guidance']

    def test_legacy(self):
        codes, guidance = self.review(comparison_reference='')
        self.assertIsNone(guidance)
        self.assertFalse(any(c.startswith('invoice_') for c in codes))

    def test_comparison(self):
        for value, expected in [('110','invoice_high'), ('90','invoice_low')]:
            codes, guidance = self.review(invoice_total=value, benchmark_total='100', esc_operator=True)
            self.assertIn('9.613', guidance)
            self.assertTrue({expected, 'invoice_contract'} <= codes)

    def test_equal(self):
        codes, _ = self.review(invoice_total='100', benchmark_total='100')
        self.assertFalse(any(c.startswith('invoice_') for c in codes))

    def test_missing_and_denied(self):
        codes, _ = self.review(benchmark_total='100', issuer_denial=True)
        self.assertTrue({'invoice_missing', 'issuer_denial'} <= codes)

    def test_invalid(self):
        for fields in [dict(benchmark_total='0'), dict(invoice_total='-1'),
                       dict(issuer_denial=True, comparison_reference='')]:
            with self.assertRaises(ValueError):
                self.review(**fields)

    def test_substance(self):
        check = dict(status='inconsistent', checked_on=date.today(),
                     evidence={'reference':'Registro divergente de teste'})
        self.assertIn('operational_substance', self.review(operations=check, ownership=check)[0])
