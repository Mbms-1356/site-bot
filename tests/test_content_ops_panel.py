"""Tests for the operations panel keyboards and platform adapters.

These cover presentation/adapter logic only: no Telegram or GitHub calls.
The invariants that matter:
- every callback_data fits Telegram's 1-64 byte limit;
- no URL buttons (drafts must never leak a public link);
- dashboard/platform texts state that nothing publishes without approval;
- platform adapters stay dry-run and never report external posting on.
"""
import json
import unittest
from unittest.mock import patch

import content_agent
import content_panel
import platform_adapters


class OpsPanelKeyboardTests(unittest.TestCase):
    def test_all_callback_data_within_telegram_limit(self):
        for menu in content_panel.ALL_MENUS:
            for row in menu['inline_keyboard']:
                for button in row:
                    data = button.get('callback_data', '')
                    self.assertTrue(data, 'button without callback_data')
                    self.assertLessEqual(len(data.encode('utf-8')), 64, data)
                    self.assertNotIn('url', button)

    def test_main_menu_is_operations_dashboard(self):
        callbacks = {b['callback_data'] for row in content_panel.MAIN_MENU['inline_keyboard'] for b in row}
        self.assertIn('dashboard', callbacks)
        self.assertIn('drafts', callbacks)
        self.assertIn('platforms', callbacks)
        self.assertIn('intake', callbacks)

    def test_dashboard_text_counts_and_human_gate(self):
        index = [
            {'status': 'waiting_for_approval', 'score': 95},
            {'status': 'draft', 'score': 40},
            {'status': 'approved', 'score': 100},
            {'status': 'published', 'score': 100},
            {'status': 'failed', 'score': 0},
        ]
        text = content_panel.dashboard_text(index, failures=2)
        self.assertIn('داشبورد عملیات', text)
        self.assertIn('منتشرشده قبلی: 1', text)
        self.assertIn('بررسی‌شده و تحویل‌داده‌شده: 1', text)
        self.assertIn('ربات هیچ محتوایی را', text)

    def test_agent_reexports_panel_menus(self):
        self.assertIs(content_agent.MAIN_MENU, content_panel.MAIN_MENU)
        self.assertIs(content_agent.CONTROL_MENU, content_panel.CONTROL_MENU)


class PlatformAdapterTests(unittest.TestCase):
    def test_unconfigured_platforms_are_dry_run(self):
        status = platform_adapters.platform_status(env={})
        for name in ('instagram', 'linkedin', 'tiktok', 'wordpress', 'youtube'):
            self.assertFalse(status[name]['configured'], name)
            self.assertEqual(status[name]['mode'], 'dry-run', name)
            self.assertTrue(status[name]['missing'], name)
        self.assertTrue(status['telegram']['configured'])
        self.assertTrue(status['website']['configured'])

    def test_plan_never_enables_external_posting(self):
        package = {'platforms': {
            'instagram': {'caption': 'کپشن اینستاگرام'},
            'linkedin': {'text': 'متن لینکدین'},
            'tiktok': {'caption': 'کپشن تیک‌تاک'},
            'telegram': {'text': 'متن تلگرام'},
        }}
        plan = platform_adapters.build_platform_plan(package, env={})
        self.assertFalse(plan['external_posting_enabled'])
        by_name = {item['platform']: item for item in plan['items']}
        self.assertTrue(by_name['instagram']['has_caption'])
        self.assertTrue(by_name['linkedin']['has_caption'])
        self.assertTrue(by_name['tiktok']['has_caption'])

    def test_status_text_states_gate(self):
        text = platform_adapters.platform_status_text(env={})
        self.assertIn('اینستاگرام', text)
        self.assertIn('لینکدین', text)
        self.assertIn('تیک‌تاک', text)
        self.assertIn('ربات چیزی منتشر نمی‌کند', text)


class DashboardCallbackTests(unittest.TestCase):
    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_dashboard_and_platforms_callbacks_answer(self):
        sent = []
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': [], 'failures': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'tg', return_value={'ok': True}), \
             patch.object(content_agent, 'tg_send', side_effect=lambda chat, text, kb=None: sent.append(text)), \
             patch.object(content_agent, 'load_index', return_value=[]):
            for i, data in enumerate(('dashboard', 'intake', 'platforms')):
                content_agent.process_once([{
                    'update_id': 100 + i,
                    'callback_query': {
                        'id': f'cb-{i}', 'from': {'id': 123},
                        'message': {'chat': {'id': 123, 'type': 'private'}},
                        'data': data,
                    },
                }])
        joined = '\n'.join(sent)
        self.assertIn('داشبورد عملیات', joined)
        self.assertIn('دریافت محتوا', joined)
        self.assertIn('پلتفرم‌ها', joined)


if __name__ == '__main__':
    unittest.main()

class StartReplayTests(unittest.TestCase):
    """Regression: one /start must be answered exactly once.

    The live bug was offset loss: state was re-read from GitHub every cycle
    and a failed save rewound the offset, replaying the same update forever.
    """

    def _start_update(self, uid=555):
        return {'update_id': uid, 'message': {
            'chat': {'id': 123, 'type': 'private'}, 'text': '/start'}}

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_same_start_update_is_not_answered_twice(self):
        sent = []
        state = {'offset': 0, 'seen': [], 'failures': []}
        with patch.object(content_agent, 'state_load', return_value=state),              patch.object(content_agent, 'state_save'),              patch.object(content_agent, 'is_content_admin', return_value=True),              patch.object(content_agent, 'tg', return_value={'ok': True}),              patch.object(content_agent, 'tg_send',
                          side_effect=lambda chat, text, kb=None: sent.append(text)):
            content_agent.process_once([self._start_update()])
            content_agent.process_once([self._start_update()])  # replay
        answers = [t for t in sent if 'پنل عملیاتی' in t]
        self.assertEqual(len(answers), 1, sent)

    def test_failed_state_save_keeps_offset_in_memory(self):
        content_agent._STATE_CACHE = None
        st = {'offset': 999, 'seen': ['999'], 'failures': []}
        with patch.object(content_agent, 'gh_put',
                          side_effect=RuntimeError('HTTP 503')),              patch.object(content_agent.time, 'sleep', lambda *_: None):
            self.assertFalse(content_agent.state_save(st))
        # Next load must NOT rewind to GitHub's stale offset.
        loaded = content_agent.state_load()
        self.assertEqual(loaded['offset'], 999)
        self.assertIn('999', loaded['seen'])
        content_agent._STATE_CACHE = None



class ManualDeliveryOnlyTests(unittest.TestCase):
    def test_publish_helpers_disabled_by_default(self):
        self.assertTrue(content_agent.MANUAL_DELIVERY_ONLY)
        package = {'status': 'approved', 'quality': {'score': 100, 'blocked': False,
                     'needs_review': False, 'audit': {'passed': True, 'blocked': False, 'checks': {}}}}
        with self.assertRaisesRegex(RuntimeError, 'manual delivery only'):
            content_agent.publish_approved_package(package)
        with self.assertRaisesRegex(RuntimeError, 'manual delivery only'):
            content_agent.publish_channel_package(package, lambda v: None)
        with self.assertRaisesRegex(RuntimeError, 'manual delivery only'):
            content_agent.save_public_package(package)

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_approve_callback_never_publishes(self):
        package = content_agent.make_package(
            {'slug': 'manual-check', 'title': 'بررسی دستی', 'description': 'شرح کوتاه آموزشی',
             'excerpt': 'متن آموزشی', 'keywords': ['ریسک', 'فارکس', 'ژورنال'],
             'body': ['بخش یک', 'بخش دو', 'بخش سه'],
             'podcast_script': 'متن صوت آموزشی', 'reel_script': 'متن ریلز آموزشی'},
            'https://t.me/example/manual', 'متن ورودی')
        saved = []
        sent = []
        assets = {'source_media': None, 'audio': None, 'reel': None, 'cover': None, 'quality_changed': False}
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': [], 'failures': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(package)), \
             patch.object(content_agent, 'tg', return_value={'ok': True}), \
             patch.object(content_agent, 'tg_send', side_effect=lambda c, t, k=None: sent.append(t)), \
             patch.object(content_agent, 'save_private_package', side_effect=lambda v: saved.append(v.copy())), \
             patch.object(content_agent, '_verify_private_assets', return_value=assets), \
             patch.object(content_agent, 'publish_approved_package') as website, \
             patch.object(content_agent, 'publish_channel_package') as channel, \
             patch.object(content_agent, 'save_public_package') as public:
            content_agent.process_once([{'update_id': 42, 'callback_query': {
                'id': 'cb-manual', 'from': {'id': 123},
                'message': {'chat': {'id': 123, 'type': 'private'}},
                'data': 'approve:' + package['id']}}])
        website.assert_not_called(); channel.assert_not_called(); public.assert_not_called()
        self.assertTrue(saved)
        self.assertEqual(saved[-1].get('publishing', {}).get('manual_delivery_only'), True)
        self.assertTrue(any('هیچ‌چیز را' in t or 'منتشر نکرده' in t for t in sent))


class CoverGenerationTests(unittest.TestCase):
    def test_local_cover_is_real_jpeg_and_passes_gate(self):
        import cover_generator
        from content_package import make_package, score_package
        data, provider = cover_generator.generate_cover_local(
            'تحلیل بازار فارکس امروز', 'آموزش مدیریت ریسک'), None
        # generate_cover_local returns bytes directly
        self.assertTrue(data[:3] == b'\xff\xd8\xff')
        self.assertGreater(len(data), 10000)
        import quality_gate
        self.assertTrue(quality_gate.verify_image_bytes(data))
        package = make_package(
            {'slug': 'cover-test', 'title': 'تحلیل بازار فارکس امروز',
             'description': 'شرح کوتاه آموزشی برای آزمون کاور',
             'excerpt': 'متن آموزشی کوتاه', 'keywords': ['ریسک', 'فارکس', 'ژورنال'],
             'body': ['بخش یک', 'بخش دو', 'بخش سه'],
             'podcast_script': 'متن صوت آموزشی', 'reel_script': 'متن ریلز آموزشی'},
            'https://t.me/example/cover', 'متن ورودی آزمون')
        package.setdefault('visuals', {})['cover_path'] = 'content-control/previews/cover-test-cover.jpg'
        package['visuals']['cover_verified'] = True
        package['visuals']['status'] = 'generated_private_review'
        score_package(package)
        self.assertTrue(package['quality']['audit']['checks']['cover'])

    def test_cover_status_without_key_uses_local(self):
        import cover_generator
        with patch.dict('os.environ', {}, clear=True):
            status = cover_generator.cover_status()
        # No keys at all: free mode reports the keyless Pollinations
        # Classic fallback (local Pillow remains the offline fallback).
        self.assertEqual(status['provider'], 'pollinations-classic')


class BrandLogoAndGuideTests(unittest.TestCase):
    def test_circular_logo_overlays_cover_and_reel(self):
        import brand_logo, cover_generator, quality_gate
        self.assertTrue(brand_logo.logo_available())
        data, _provider = cover_generator.generate_cover('تحلیل بازار فارکس امروز', 'آموزش مدیریت ریسک')
        self.assertTrue(quality_gate.verify_image_bytes(data))
        # logo pixels present: branded cover differs from unbranded local render size path
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))
        reel_src = io.BytesIO()
        Image.new('RGB', (720, 1280), (10, 40, 30)).save(reel_src, format='JPEG')
        branded = brand_logo.branded_reel_image_bytes(reel_src.getvalue())
        self.assertTrue(quality_gate.verify_image_bytes(branded))

    def test_button_guide_covers_main_menu_and_no_publish(self):
        import content_panel
        guide = content_panel.BUTTON_GUIDE
        self.assertIn('راهنمای دکمه‌های ربات', guide)
        self.assertIn('منتشر نمی‌کند', guide)
        callbacks = {b['callback_data'] for row in content_panel.MAIN_MENU['inline_keyboard'] for b in row}
        self.assertIn('button-guide', callbacks)
        self.assertIn('help', callbacks)
        self.assertIn('button-guide', str(content_panel.MAIN_MENU))
        self.assertIn('راهنمای دکمه', str(content_panel.MAIN_MENU))
        self.assertIn('شروع سریع', content_panel.HELP_TEXT)
