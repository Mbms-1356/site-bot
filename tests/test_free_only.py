"""Free-only mode tests: no paid provider is required anywhere.

Invariants:
- the trade-report button is visible on the MAIN menu (not buried);
- with no API keys at all, make_article still returns a local draft built
  from the admin's own source (zero-cost fallback);
- vision with no key falls back to OCR and never fabricates trade levels;
- free model lists contain only ":free" OpenRouter models;
- covers stay local in free mode even if a PAID external key exists, while
  the free Pollinations providers are allowed (they cost nothing).
"""
import os
import unittest
from unittest.mock import patch

import content_agent
import content_panel
import cover_generator
import private_intake


class MainMenuTradeButtonTests(unittest.TestCase):
    def test_trade_report_button_on_main_menu(self):
        callbacks = {b['callback_data'] for row in content_panel.MAIN_MENU['inline_keyboard'] for b in row}
        self.assertIn('intake-trade', callbacks)
        texts = ' '.join(b['text'] for row in content_panel.MAIN_MENU['inline_keyboard'] for b in row)
        self.assertIn('گزارش معامله', texts)
        self.assertIn('حالت رایگان', content_panel.BUTTON_GUIDE)


class FreeModelListTests(unittest.TestCase):
    def test_free_models_are_all_free_tier(self):
        for model in content_agent.FREE_TEXT_MODELS + content_agent.FREE_VISION_MODELS:
            self.assertTrue(model.endswith(':free'), model)
        self.assertTrue(content_agent.FREE_ONLY)


class LocalFallbackTests(unittest.TestCase):
    def test_make_article_without_any_key_uses_local_fallback(self):
        source = 'مدیریت ریسک در فارکس یعنی تعیین حد ضرر قبل از ورود. حجم معامله باید بر اساس سرمایه مشخص شود. احساسات را کنار بگذارید و طبق برنامه پیش بروید.'
        with patch.object(content_agent, 'OPENROUTER', ''), patch.object(content_agent, 'GROQ', ''):
            article = content_agent.make_article(source, '')
        self.assertIsNotNone(article)
        self.assertEqual(article.get('_provider'), 'local_free_fallback')
        self.assertIn('مدیریت ریسک', ' '.join(article.get('body') or []))
        self.assertTrue(article.get('title'))

    def test_vision_trade_report_without_key_never_fabricates_levels(self):
        with patch.object(content_agent, 'OPENROUTER', ''):
            result = content_agent.vision_analyze(b'\xff\xd8\xff fake jpeg', 'trade-report.jpg')
        self.assertEqual(result, '')

    def test_cover_ignores_paid_external_key_in_free_mode(self):
        with patch.dict(os.environ, {'CONTENT_FREE_ONLY': '1', 'OPENAI_IMAGE_API_KEY': 'sk-fake'}):
            status = cover_generator.cover_status()
        # A paid external key is never used in free mode; the keyless
        # Pollinations Classic fallback is the reported free provider.
        self.assertNotEqual(status['provider'], cover_generator.PROVIDER_EXTERNAL)
        self.assertEqual(status['provider'], cover_generator.PROVIDER_POLLINATIONS_CLASSIC)

    def test_cover_status_reports_free_pollinations_with_key(self):
        with patch.dict(os.environ, {'CONTENT_FREE_ONLY': '1',
                                     'POLLINATIONS_API_KEY': 'sk_free',
                                     'POLLINATIONS_FREE_ONLY_KEY': '1'}):
            status = cover_generator.cover_status()
        self.assertEqual(status['provider'], cover_generator.PROVIDER_POLLINATIONS)

    def test_pollinations_key_alone_never_spends_without_opt_in(self):
        # A key by itself must not silently spend Pollen: without the
        # explicit zero-cost opt-in the keyless Classic path is reported.
        with patch.dict(os.environ, {'CONTENT_FREE_ONLY': '1',
                                     'POLLINATIONS_API_KEY': 'sk_free'}):
            status = cover_generator.cover_status()
        self.assertEqual(status['provider'], cover_generator.PROVIDER_POLLINATIONS_CLASSIC)

    def test_cover_status_reports_classic_fallback_without_key(self):
        env = {'CONTENT_FREE_ONLY': '1'}
        with patch.dict(os.environ, env, clear=True):
            status = cover_generator.cover_status()
        self.assertEqual(status['provider'], cover_generator.PROVIDER_POLLINATIONS_CLASSIC)


class TradeReportVisionWiringTests(unittest.TestCase):
    def test_trade_mode_passes_special_name_to_vision_but_real_name_to_ocr(self):
        seen = {'vision': [], 'ocr': []}

        def fake_vision(data, name):
            seen['vision'].append(name)
            return ('{"symbol":"XAUUSD","timeframe":"5m","entry":3654.135,'
                    '"sl":3657.874,"tp":3584.258,"live":3653.840}')

        def fake_ocr(data, name):
            seen['ocr'].append(name)
            return ''

        sent = []
        uploads = []
        with patch.object(private_intake, 'ocr_image', side_effect=fake_ocr), \
             patch.object(private_intake, 'classify', return_value='image'):
            processed = private_intake.process_private_upload(
                {'chat': {'id': 123},
                 'photo': [{'file_id': 'file-1'}],
                 'caption': 'ورود: 3,657.901 حد ضرر: 3,666.091 هدف: 3,584.258'},
                {}, lambda file_id: b'fake-jpeg', lambda data, name: '',
                lambda source, transcript: None, lambda path: '',
                lambda path, value, message: None,
                lambda chat_id, text, keyboard=None: sent.append(text),
                {},
                put_binary=lambda path, data, message: None,
                analyze_image=fake_vision,
                tg_upload=lambda *args, **kwargs: uploads.append((args, kwargs)),
            )
        self.assertTrue(processed)
        # Telegram names photos upload.jpg; vision needs the special suffix
        # to select the trade-report prompt, OCR keeps the real name.
        self.assertEqual(seen['vision'], ['trade-report.jpg'])
        self.assertEqual(seen['ocr'], ['upload.jpg'])
        # Caption-only delivery: the signal caption rides ON the branded
        # chart photo (sendPhoto caption), not in a separate text message.
        self.assertEqual(len(uploads), 1)
        _args, _kwargs = uploads[0]
        photo_caption = _args[5] if len(_args) > 5 else _kwargs.get('caption', '')
        self.assertIn('FOREXIN.TURKASLANI', photo_caption)
        self.assertIn('1:8.99', photo_caption)
        self.assertFalse(any('FOREXIN.TURKASLANI' in text for text in sent))


if __name__ == '__main__':
    unittest.main()
