"""Live-price lookup + colour-teaching tests for trade reports.

Invariants:
- the vision prompt teaches the admin's colour method (line colour ->
  same-colour axis label; live price from the last candle's colour) with
  the confirmed BTCUSDT example numbers;
- fetch_live_price uses only free public endpoints (Binance ticker /
  Stooq), needs no key, and returns None for unknown symbols so callers
  fall back to the price printed on the chart;
- in the intake flow an exchange price overrides the chart live price,
  while admin-typed corrections still win inside build_report.
"""
import json
import unittest
from unittest.mock import patch

import exchange_price
import trade_report as tr


class ColourTeachingPromptTests(unittest.TestCase):
    def test_vision_prompt_teaches_colour_method(self):
        prompt = tr.VISION_PROMPT
        for needle in ('هم‌رنگ', 'آخرین کندل', '50,281.50', '50,819.83', '46,546.16'):
            self.assertIn(needle, prompt)

    def test_admin_btc_numbers_make_a_sell_caption(self):
        vision = {'symbol': 'BTCUSDT', 'timeframe': '5m',
                  'entry': 50281.50, 'sl': 50819.83, 'tp': 46546.16,
                  'live': 49300.98}
        result = tr.build_report(vision, '', post_type='live')
        self.assertEqual(result['status'], 'caption', result)
        self.assertEqual(result['trade']['direction'], 'SELL')
        self.assertIn('🔴 فروش | BTCUSDT | 5m', result['caption'])
        self.assertIn('• 🔵 ورود: 50,281.500', result['caption'])
        self.assertIn('• 🟥 حد ضرر: 50,819.830', result['caption'])
        self.assertIn('• 🔵 هدف: 46,546.160', result['caption'])


class ExchangePriceTests(unittest.TestCase):
    def test_binance_ticker_for_usdt_pair(self):
        def fake_get(url):
            self.assertIn('api.binance.com', url)
            self.assertIn('BTCUSDT', url)
            return json.dumps({'symbol': 'BTCUSDT', 'price': '49300.980'})

        with patch.object(exchange_price, '_get_text', side_effect=fake_get):
            self.assertEqual(exchange_price.fetch_live_price('BTCUSDT'), 49300.98)

    def test_stooq_fallback_for_xauusd(self):
        calls = []

        def fake_get(url):
            calls.append(url)
            if 'binance' in url:
                raise OSError('blocked')
            return ('Symbol,Date,Time,Open,High,Low,Close,Volume\n'
                    'XAUUSD,2026-12-27,00:00:00,2600.0,2650.0,2590.0,2641.25,0')

        with patch.object(exchange_price, '_get_text', side_effect=fake_get):
            self.assertEqual(exchange_price.fetch_live_price('XAUUSD'), 2641.25)
        self.assertTrue(any('stooq' in url for url in calls))

    def test_unknown_symbol_returns_none_without_network(self):
        with patch.object(exchange_price, '_get_text',
                          side_effect=AssertionError('network must not be called')):
            self.assertIsNone(exchange_price.fetch_live_price('XXXX'))
            self.assertIsNone(exchange_price.fetch_live_price(''))
            self.assertIsNone(exchange_price.fetch_live_price('BTC/USDT<script>'))


if __name__ == '__main__':
    unittest.main()
