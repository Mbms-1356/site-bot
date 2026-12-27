"""Tests for TradingView trade-report captions (trade_report) and its button.

Logic only: no Telegram/GitHub/vision calls. Invariants from the master prompt:
- admin corrections always win over the vision reading;
- arithmetic is exact (worked XAUUSD example: RR 1:8.99, +0.50R);
- geometry decides direction; mismatches ask instead of inventing;
- caption format: brand links first (Telegram/Instagram/YouTube/web),
  3-decimal prices, signed 2-decimal values, one slogan, full disclaimer,
  and <= CAPTION_MAX_CHARS (safety margin under Telegram's 1024 cap);
- nothing publishes: build_report is pure.
"""
import unittest

import brand_logo
import content_panel
import trade_report as tr


VISION = {'symbol': 'XAUUSD', 'timeframe': '5m', 'entry': 3654.135,
          'sl': 3657.874, 'tp': 3584.258, 'live': 3653.840}
CAPTION_FIX = 'ورود: 3,657.901 حد ضرر: 3,666.091 هدف: 3,584.258'


class TradeReportPostTypeTests(unittest.TestCase):
    def test_detect_post_type_from_caption_words(self):
        self.assertEqual(tr.detect_post_type(''), 'live')
        self.assertEqual(tr.detect_post_type('آپدیت سیگنال، هنوز در جریان است'), 'update')
        self.assertEqual(tr.detect_post_type('به‌روزرسانی معامله'), 'update')
        self.assertEqual(tr.detect_post_type('تی‌پی خورد'), 'final')
        self.assertEqual(tr.detect_post_type('حد ضرر خورد'), 'final')
        self.assertEqual(tr.detect_post_type('نتیجه نهایی'), 'final')

    def test_update_caption_has_progress_and_no_open_pl(self):
        result = tr.build_report(VISION, 'آپدیت سیگنال ' + CAPTION_FIX, post_type='update')
        self.assertEqual(result['status'], 'caption', result)
        self.assertIn('به‌روزرسانی معامله', result['caption'])
        self.assertNotIn('سود باز:', result['caption'])
        self.assertIn('پیشرفت به هدف:', result['caption'])

    def test_final_tp_caption_closes_at_tp(self):
        result = tr.build_report(VISION, 'تی‌پی خورد ' + CAPTION_FIX, post_type='final')
        self.assertEqual(result['status'], 'caption', result)
        self.assertIn('تارگت با موفقیت فعال شد', result['caption'])
        self.assertIn('• بسته شد: 3,584.258', result['caption'])
        self.assertIn('• نتیجه: +73.64 پوینت | RR = 1:8.99', result['caption'])
        self.assertNotIn('معامله در جریان است', result['caption'])

    def test_final_sl_caption_closes_at_sl(self):
        result = tr.build_report(VISION, 'حد ضرر خورد ' + CAPTION_FIX, post_type='final')
        self.assertEqual(result['status'], 'caption', result)
        self.assertIn('حد ضرر فعال شد', result['caption'])
        self.assertIn('• بسته شد: 3,666.091', result['caption'])
        self.assertIn('• نتیجه: −8.19 پوینت | RR = 1:8.99', result['caption'])


class TradeReportBtcExampleTests(unittest.TestCase):
    """The user's BTCUSDT screenshot: same-colour lines, labels decide."""

    def test_btc_sell_example_exact(self):
        vision = {'symbol': 'BTCUSDT', 'timeframe': '5m', 'entry': 50281.50,
                  'sl': 50819.83, 'tp': 46557.15, 'live': 49295.86}
        result = tr.build_report(vision, '', post_type='live')
        self.assertEqual(result['status'], 'caption', result)
        trade = result['trade']
        self.assertEqual(trade['direction'], 'SELL')
        self.assertAlmostEqual(trade['risk_points'], 538.33, places=2)
        self.assertAlmostEqual(trade['reward_points'], 3724.35, places=2)
        self.assertAlmostEqual(trade['rr'], 6.92, places=2)
        self.assertAlmostEqual(trade['open_pl_points'], 985.64, places=2)
        self.assertAlmostEqual(trade['open_pl_r'], 1.83, places=2)
        self.assertIn('🔴 فروش | BTCUSDT | 5m', result['caption'])
        self.assertIn('• 🎯 ریسک به ریوارد: 1:6.92', result['caption'])
        self.assertLessEqual(result['char_count'], tr.CAPTION_MAX_CHARS)


class TradeReportChartLogoTests(unittest.TestCase):
    def test_branded_chart_bytes_adds_circular_logo_once(self):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (1600, 900), (10, 10, 12)).save(buf, format='JPEG', quality=85)
        branded = brand_logo.branded_chart_bytes(buf.getvalue())
        self.assertNotEqual(branded, buf.getvalue())
        img = Image.open(io.BytesIO(branded)).convert('RGB')
        self.assertTrue(brand_logo.has_brand_logo(img))
        # Second pass is a no-op: the chart already carries the logo.
        self.assertEqual(brand_logo.branded_chart_bytes(branded), branded)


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
        # Admin rule (2026-12-27): the trade-report caption carries NO social
        # links/handles at all — only brand name, beauty, slogan and levels.
        # Platform symbols/links belong to the OTHER outputs (each platform
        # leads with its own symbol in content_package), never here.
        self.assertTrue(c.startswith('✨ FOREXIN.TURKASLANI ✨'), c[:60])
        self.assertIn('🟠 نقدینگی، انضباط، ریسک‌مندی 🟠', c)
        self.assertNotIn('@', c)
        self.assertNotIn('http', c.lower())
        self.assertNotIn('.com', c.lower())
        self.assertNotIn('forexin_turkaslanifree', c)
        self.assertNotIn('Forexin_Turkaslani_Base', c)
        self.assertNotIn('Forexin.turkaslani', c)
        self.assertNotIn('github.io', c)
        self.assertIn('🟡 XAUUSD | SELL | 5m — معامله باز', c)
        self.assertIn('⬛ FOREXIN.TURKASLANI — 🟡 نقدینگی، انضباط، ریسک‌مندی', c)
        self.assertNotIn('**', c)
        self.assertIn('🔴 فروش | XAUUSD | 5m', c)
        self.assertIn('• 🔵 ورود: 3,657.901', c)
        self.assertIn('• 🟥 حد ضرر: 3,666.091', c)
        self.assertIn('• 🔵 هدف: 3,584.258', c)
        self.assertIn('🎯 ریسک به ریوارد: 1:8.99', c)
        self.assertIn('• 🟡 قیمت فعلی: 3,653.840', c)
        self.assertIn('• سود باز: +4.06 پوینت (+0.50R)', c)
        self.assertIn('⏳ معامله در جریان است', c)
        self.assertLessEqual(len(c), tr.CAPTION_MAX_CHARS)
        self.assertLessEqual(tr.CAPTION_MAX_CHARS, 900)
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
        self.assertIn('caption_too_long', tr.self_check(trade, 'x' * (tr.CAPTION_MAX_CHARS + 1)))
        # Any social handle/link sneaking back into this caption is blocked.
        self.assertIn('social_link_in_caption',
                      tr.self_check(trade, self.caption + '\n@forexin_turkaslanifree'))
        self.assertIn('social_link_in_caption',
                      tr.self_check(trade, self.caption + '\nhttps://example.com'))

    def test_new_slogans_pass_self_check(self):
        for idx in range(len(tr.SLOGANS)):
            result = tr.build_report(VISION, CAPTION_FIX, post_type='live', slogan=idx)
            self.assertEqual(result['status'], 'caption', result)
            self.assertIn(tr.SLOGANS[idx], result['caption'])
            self.assertLessEqual(result['char_count'], tr.CAPTION_MAX_CHARS)


class PlatformSymbolLeadTests(unittest.TestCase):
    """Each non-trade-report output leads with its OWN platform symbol."""

    def test_each_platform_output_starts_with_its_symbol(self):
        import content_package as cp
        article = {'title': 'تست نماد پلتفرم', 'slug': 'symbol-test',
                   'description': 'توضیح کوتاه آزمایشی برای بررسی نماد ابتدای خروجی.',
                   'excerpt': 'توضیح کوتاه آزمایشی برای بررسی نماد ابتدای خروجی.',
                   'keywords': ['مدیریت ریسک', 'LIT'],
                   'body': [{'heading': 'قدم اول', 'content': 'متن قدم اول آموزشی.'},
                            {'heading': 'قدم دوم', 'content': 'متن قدم دوم آموزشی.'},
                            {'heading': 'قدم سوم', 'content': 'متن قدم سوم آموزشی.'}],
                   'podcast_script': 'متن صوتی آزمایشی', 'reel_script': 'متن ریلز آزمایشی'}
        pkg = cp.make_package(article, 'https://example.test/src', 'منبع آزمایشی کامل')
        p = pkg['platforms']
        self.assertTrue(p['instagram']['caption'].startswith(cp.PLATFORM_SYMBOLS['instagram']), p['instagram']['caption'][:40])
        self.assertTrue(p['telegram']['text'].startswith(cp.PLATFORM_SYMBOLS['telegram']), p['telegram']['text'][:40])
        self.assertTrue(p['whatsapp']['text'].startswith(cp.PLATFORM_SYMBOLS['whatsapp']), p['whatsapp']['text'][:40])
        self.assertTrue(p['tiktok']['caption'].startswith(cp.PLATFORM_SYMBOLS['tiktok']), p['tiktok']['caption'][:40])
        self.assertTrue(p['youtube']['description'].startswith(cp.PLATFORM_SYMBOLS['youtube']), p['youtube']['description'][:40])
        self.assertTrue(p['linkedin']['text'].startswith(cp.PLATFORM_SYMBOLS['linkedin']), p['linkedin']['text'][:40])
        self.assertTrue(p['x']['text'].startswith(cp.PLATFORM_SYMBOLS['x']), p['x']['text'][:40])
        # Only the FIRST line must be that platform's own symbol header;
        # full brand links at the END (brand_config) are fine and expected.
        self.assertEqual(p['youtube']['description'].splitlines()[0], cp.PLATFORM_SYMBOLS['youtube'])
        self.assertEqual(p['instagram']['caption'].splitlines()[0], cp.PLATFORM_SYMBOLS['instagram'])
        self.assertNotIn('▶️ یوتیوب', p['instagram']['caption'].splitlines()[0])
        self.assertNotIn('📷 اینستاگرام', p['youtube']['description'].splitlines()[0])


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
