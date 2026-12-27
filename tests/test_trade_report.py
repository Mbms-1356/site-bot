"""Tests for TradingView trade-report captions (trade_report) and its button.

Logic only: no Telegram/GitHub/vision calls. Invariants from the master prompt:
- admin corrections always win over the vision reading;
- arithmetic is exact (worked XAUUSD example: RR 1:8.99, +0.50R);
- geometry decides direction; mismatches ask instead of inventing;
- caption format: 3-decimal prices, signed 2-decimal values, one slogan,
  single-asterisk brand bold, full disclaimer, < 1024 chars;
- nothing publishes: build_report is pure.
"""
import unittest

import content_panel
import trade_report as tr


VISION = {'symbol': 'XAUUSD', 'timeframe': '5m', 'entry': 3654.135,
          'sl': 3657.874, 'tp': 3584.258, 'live': 3653.840}
CAPTION_FIX = 'ورود: 3,657.901 حد ضرر: 3,666.091 هدف: 3,584.258'


class TradeReportMathTests(unittest.TestCase):
    def test_worked_example_exact(self):
        result = tr.build_report(VISION, CAPTION_FIX, post_type='live')
        self.assertEqual(result['status'], 'caption', result)
        trade = result['trade']
        self.assertEqual(trade['direction'], 'SELL')
        self.assertAlmostEqual(trade['risk_points'], 8.190, places=2)
        self.assertAlmostEqual(trade['reward_points'], 73.643, places=2)
        self.assertAlmostEqual(trade['rr'], 8.99, places=2)
        self.assertAlmostEqual(trade['open_pl_points'], 4.061, places=2)
        self.assertAlmostEqual(trade['open_pl_r'], 0.50, places=2)
        self.assertAlmostEqual(trade['progress_pct'], 5.5, places=1)
        self.assertEqual(result['log_record']['rr'], 8.99)
        self.assertEqual(sorted(result['corrections_applied']), ['entry', 'sl', 'tp'])

    def test_corrections_win_and_parse_persian(self):
        parsed = tr.parse_corrections(CAPTION_FIX)
        self.assertEqual(parsed['entry'], 3657.901)
        self.assertEqual(parsed['sl'], 3666.091)
        self.assertEqual(parsed['tp'], 3584.258)
        self.assertEqual(tr.parse_corrections(''), {})

    def test_geometry_buy_sell_and_mismatch(self):
        self.assertEqual(tr.infer_direction(100, 110, 90), 'SELL')
        self.assertEqual(tr.infer_direction(100, 90, 120), 'BUY')
        self.assertIsNone(tr.infer_direction(100, 110, 120))

    def test_missing_levels_ask_never_invent(self):
        result = tr.build_report({'symbol': 'XAUUSD'}, '', post_type='live')
        self.assertEqual(result['status'], 'ask')
        self.assertEqual(result['caption'], '')
        self.assertIn('ورود', result['admin_message'])

    def test_geometry_mismatch_asks(self):
        result = tr.build_report({'entry': 100, 'sl': 110, 'tp': 120}, '')
        self.assertEqual(result['status'], 'ask')
        self.assertIn('هندسه', result['admin_message'])

    def test_rr_below_one_is_flagged(self):
        trade = tr.compute_trade({'entry': 100, 'sl': 90, 'tp': 105, 'live': 102})
        self.assertEqual(trade['direction'], 'BUY')
        self.assertLess(trade['rr'], 1.0)
        self.assertEqual(trade.get('warning'), 'rr_below_1_recheck_levels')


class TradeReportCaptionTests(unittest.TestCase):
    def setUp(self):
        self.result = tr.build_report(VISION, CAPTION_FIX, post_type='live')
        self.caption = self.result['caption']

    def test_caption_format_rules(self):
        c = self.caption
        self.assertIn('*FOREXIN.TURKASLANI*', c)
        self.assertNotIn('**', c)
        self.assertIn('🔴 فروش | XAUUSD | 5m', c)
        self.assertIn('• 🔵 ورود: 3,657.901', c)
        self.assertIn('• 🟥 حد ضرر: 3,666.091', c)
        self.assertIn('• 🔵 هدف: 3,584.258', c)
        self.assertIn('ریسک به ریوارد: 1:8.99', c)
        self.assertIn('• 🟡 قیمت فعلی: 3,653.840', c)
        self.assertIn('• سود باز: +4.06 پوینت (+0.50R)', c)
        self.assertIn('⏳ معامله در جریان است', c)
        self.assertLessEqual(len(c), 1024)
        self.assertEqual(c.count('✨ «'), 1)
        self.assertTrue(c.rstrip().endswith(tr.DISCLAIMER))
        self.assertNotIn('`', c)

    def test_update_and_final_post_types(self):
        upd = tr.build_report(VISION, CAPTION_FIX, post_type='update')['caption']
        self.assertIn('📊 به‌روزرسانی معامله', upd)
        self.assertIn('پیشرفت به هدف: 5.5٪', upd)
        self.assertNotIn('سود باز:', upd)
        # final: confirmed (corrected) levels + close/outcome fields
        confirmed = tr.resolve_levels(VISION, tr.parse_corrections(CAPTION_FIX))
        t = tr.compute_trade(confirmed)
        t.update({'close_price': 3584.258, 'result_points': 73.643,
                  'outcome_text': '🟢 «تارگت با موفقیت فعال شد»'})
        fin = tr.render_caption(t, symbol='XAUUSD', timeframe='5m', post_type='final')
        self.assertIn('• بسته شد: 3,584.258', fin)
        self.assertIn('• نتیجه: +73.64 پوینت | RR = 1:8.99', fin)
        self.assertIn('تارگت با موفقیت فعال شد', fin)
        self.assertNotIn('معامله در جریان است', fin)

    def test_self_check_catches_broken_caption(self):
        trade = self.result['trade']
        self.assertEqual(tr.self_check(trade, self.caption), [])
        self.assertIn('double_asterisk', tr.self_check(trade, '**x**'))
        self.assertIn('missing_disclaimer', tr.self_check(trade, 'x'))


class TradeReportButtonTests(unittest.TestCase):
    def test_button_exists_everywhere_needed(self):
        intake = {b['callback_data'] for row in content_panel.INTAKE_MENU['inline_keyboard'] for b in row}
        self.assertIn('intake-trade', intake)
        self.assertIn('گزارش معامله', content_panel.BUTTON_GUIDE)
        for row in content_panel.INTAKE_MENU['inline_keyboard']:
            for button in row:
                self.assertLessEqual(len(button['callback_data'].encode('utf-8')), 64)


if __name__ == '__main__':
    unittest.main()
