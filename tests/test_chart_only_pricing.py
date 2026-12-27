"""Chart-only pricing guard for trade reports.

Admin rule (2026-12-27): the live price must NEVER come from an exchange
or any external source — everything is already in the screenshot. The
three drawn lines (SL / ENTER / TP) take the price-axis label in exactly
their own colour; the live price is the axis label matching the last
candle's colour. These tests lock that behaviour in.
"""
import unittest

import trade_report as tr


class ChartOnlyPricingTests(unittest.TestCase):
    def test_vision_prompt_says_photo_only(self):
        prompt = tr.VISION_PROMPT
        self.assertIn('فقط از خودِ همین عکس', prompt)
        self.assertIn('هیچ قیمتی از بیرون عکس', prompt)
        self.assertIn('صرافی', prompt)
        # The three-line colour method with the confirmed BTC example.
        for needle in ('سه خط', 'SL', 'ENTER', 'TP', 'هم‌رنگ',
                       '50,281.50', '50,819.83', '46,546.16', 'آخرین کندل'):
            self.assertIn(needle, prompt)

    def test_no_exchange_module_is_used_by_intake(self):
        import private_intake
        import inspect
        source = inspect.getsource(private_intake.process_private_upload)
        self.assertNotIn('fetch_live_price', source)
        self.assertNotIn('exchange_price', source)

    def test_btc_example_caption_from_photo_numbers_only(self):
        vision = {'symbol': 'BTCUSDT', 'timeframe': '5m',
                  'entry': 50281.50, 'sl': 50819.83, 'tp': 46546.16,
                  'live': 49300.98}
        result = tr.build_report(vision, '', post_type='live')
        self.assertEqual(result['status'], 'caption', result)
        self.assertEqual(result['trade']['direction'], 'SELL')
        self.assertIn('• 🔵 ورود: 50,281.500', result['caption'])
        self.assertIn('• 🟥 حد ضرر: 50,819.830', result['caption'])
        self.assertIn('• 🔵 هدف: 46,546.160', result['caption'])
        self.assertIn('• 🎯 ریسک به ریوارد: 1:6.94', result['caption'])
        # Admin rule: NO social links/handles in the trade-report caption
        # (platform symbols belong to the other outputs only); length safe.
        self.assertNotIn('@', result['caption'])
        self.assertNotIn('http', result['caption'].lower())
        self.assertLessEqual(result['char_count'], tr.CAPTION_MAX_CHARS)


if __name__ == '__main__':
    unittest.main()
