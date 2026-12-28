import base64
import json
import sys
import types
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import assistant_tts
import content_agent
import private_intake
import quality_gate
import session_publisher
import invite_policy


def passing_quality():
    checks = {
        'risk_notice': True, 'keywords': True, 'body': True, 'hook_strength': True,
        'cta': True, 'platform_captions': True, 'cover': True,
        'subtitle_safe_frame': True, 'not_duplicate': True, 'video_technical': True,
    }
    return {
        'score': 100, 'blocked': False, 'needs_review': False,
        'audit': {'passed': True, 'blocked': False, 'checks': checks},
    }


def valid_article():
    return {
        'slug': 'risk-basics',
        'title': 'مدیریت ریسک در معامله',
        'description': 'روش آموزشی برای تعریف ریسک پیش از تصمیم‌گیری.',
        'excerpt': 'پیش از هر تصمیم، اندازه ریسک و نقطه خروج را در ژورنال ثبت کنید.',
        'keywords': ['ریسک', 'فارکس', 'ژورنال'],
        'body': ['بخش یک', 'بخش دو', 'بخش سه'],
        'podcast_script': 'این محتوا صرفاً آموزشی است و توصیه معاملاتی یا تضمین سود نیست.',
        'reel_script': 'یک توضیح آموزشی کامل درباره مدیریت ریسک.',
    }


class PrivateReviewTests(unittest.TestCase):
    def setUp(self):
        self._manual_patch = patch.object(content_agent, 'MANUAL_DELIVERY_ONLY', False)
        self._manual_patch.start()

    def tearDown(self):
        self._manual_patch.stop()

    def test_private_text_intake_stages_draft_and_audio_without_public_link(self):
        json_writes = []
        binary_writes = []
        sent_messages = []
        sent_assets = []
        previews = []
        article = {
            'slug': 'risk-basics',
            'title': 'اصول مدیریت ریسک',
            'description': 'یک توضیح آموزشی کوتاه.',
            'excerpt': 'ریسک را پیش از تصمیم مشخص کنید.',
            'keywords': ['ریسک', 'فارکس', 'ژورنال'],
            'body': ['بخش نخست', 'بخش دوم', 'بخش سوم'],
            'podcast_script': 'ریسک را پیش از تصمیم مشخص کنید.',
            'reel_script': 'یک متن کامل آموزشی درباره مدیریت ریسک.',
        }

        private_intake.process_private_upload(
            {'chat': {'id': 123}, 'text': 'یک متن آموزشی درباره مدیریت ریسک'},
            {}, lambda file_id: b'', lambda data, name: '',
            lambda source, transcript: article,
            lambda path: '',
            lambda path, value, message: json_writes.append((path, value)),
            lambda chat_id, text, keyboard=None: sent_messages.append(text),
            {'reply_markup': 'review'},
            put_binary=lambda path, data, message: binary_writes.append((path, data)),
            make_audio=lambda text: b'mp3-data',
            tg_upload=lambda *args, **kwargs: sent_assets.append(args),
            preview_package_fn=lambda *args, **kwargs: previews.append(args),
        )

        self.assertTrue(any(path.startswith('content-control/drafts/') for path, _ in json_writes))
        self.assertTrue(any(path.startswith('content-control/previews/generated/') for path, _ in binary_writes))
        self.assertTrue(previews)
        # Admin rule (2026-12-28): no explanatory "draft created" chatter.
        # Delivery is the assets + copy-ready captions only; the preview
        # callback above is what sends the full texts in production.
        self.assertFalse(any('پیش‌نویس خصوصی' in text for text in sent_messages))
        self.assertFalse(any('در حال بررسی' in text or 'در حال ساخت' in text for text in sent_messages))
        self.assertFalse(any('github.com' in text.lower() for text in sent_messages))

    def test_content_control_paths_are_forced_to_private_repository(self):
        path = 'content-control/drafts/draft-1.json'
        encoded = base64.b64encode(b'private').decode()
        with patch.object(content_agent, 'gh_json', return_value={'content': encoded}) as fetch, \
             patch.object(content_agent, 'gh_put') as put:
            self.assertEqual(content_agent.gh_text(path, content_agent.SITE_REPO), 'private')
            self.assertEqual(fetch.call_args.args[1], content_agent.DRAFT_REPO)
            content_agent.put_json(path, {'status': 'draft'}, 'test draft', repo=content_agent.SITE_REPO)
            self.assertEqual(put.call_args.args[3], content_agent.DRAFT_REPO)

    def test_private_staging_preflight_requires_approved_private_writable_repo(self):
        metadata = {'full_name': 'Mbms-1356/mahdi-', 'private': True,
                    'permissions': {'push': True}}
        with patch.object(content_agent, 'TOKEN', '12345:valid_test-token'), \
             patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123'), \
             patch.object(content_agent, 'DRAFT_REPO', 'Mbms-1356/mahdi-'), \
             patch.object(content_agent, 'STAGING_PAT', 'test-secret'), \
             patch.object(content_agent, 'http', return_value=json.dumps(metadata).encode()):
            self.assertTrue(content_agent.validate_private_staging())

        with patch.object(content_agent, 'TOKEN', '12345:valid_test-token'), \
             patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123'), \
             patch.object(content_agent, 'DRAFT_REPO', 'other-owner/public'), \
             patch.object(content_agent, 'STAGING_PAT', 'test-secret'), \
             patch.object(content_agent, 'http') as request:
            with self.assertRaisesRegex(RuntimeError, 'approved destination'):
                content_agent.validate_private_staging()
            request.assert_not_called()

        with patch.object(content_agent, 'TOKEN', '12345:valid_test-token'), \
             patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '-10042'), \
             patch.object(content_agent, 'DRAFT_REPO', 'Mbms-1356/mahdi-'), \
             patch.object(content_agent, 'STAGING_PAT', 'test-secret'), \
             patch.object(content_agent, 'http') as request:
            with self.assertRaisesRegex(RuntimeError, 'private one-to-one'):
                content_agent.validate_private_staging()
            request.assert_not_called()

        for invalid in (
            {'full_name': 'Mbms-1356/mahdi-', 'private': False, 'permissions': {'push': True}},
            {'full_name': 'Mbms-1356/mahdi-', 'private': True, 'permissions': {'push': False}},
            {'full_name': 'Mbms-1356/mahdi-', 'private': True},
        ):
            with self.subTest(metadata=invalid), \
                 patch.object(content_agent, 'TOKEN', '12345:valid_test-token'), \
                 patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123'), \
                 patch.object(content_agent, 'DRAFT_REPO', 'Mbms-1356/mahdi-'), \
                 patch.object(content_agent, 'STAGING_PAT', 'test-secret'), \
                 patch.object(content_agent, 'http', return_value=json.dumps(invalid).encode()):
                with self.assertRaises(RuntimeError):
                    content_agent.validate_private_staging()

    def test_private_text_package_id_is_stable_for_same_telegram_update(self):
        article = {'slug': 'stable-id', 'title': 'عنوان آموزشی', 'description': 'شرح کوتاه',
                   'excerpt': 'متن آموزشی', 'keywords': ['ریسک'], 'body': ['بخش'],
                   'podcast_script': 'متن صوت'}

        def run_once():
            writes = []
            private_intake.process_private_upload(
                {'chat': {'id': 123}, 'text': 'متن آموزشی تکرارشونده'}, {},
                lambda file_id: b'', lambda data, name: '',
                lambda source, transcript: article, lambda path: '',
                lambda path, value, message: writes.append((path, value)),
                lambda *args, **kwargs: None, {},
                request_id=991)
            draft = next(value for path, value in writes
                         if path.startswith('content-control/drafts/'))
            return draft['id']

        self.assertEqual(run_once(), run_once())

    def test_private_media_storage_failure_stops_draft_generation(self):
        make_article = Mock(return_value={'title': 'should not be generated'})
        with patch.object(private_intake, 'classify', return_value='image'):
            with self.assertRaisesRegex(ConnectionError, 'private storage unavailable'):
                private_intake.process_private_upload(
                    {'chat': {'id': 123}, 'photo': [{'file_id': 'file-1'}]}, {},
                    lambda file_id: b'fake-image-bytes', lambda data, name: '', make_article,
                    lambda path: '', lambda path, value, message: None,
                    lambda *args, **kwargs: None, {},
                    put_binary=Mock(side_effect=ConnectionError('private storage unavailable')))
        make_article.assert_not_called()

    def test_private_document_is_staged_and_sent_for_human_review(self):
        document_bytes = b'%PDF-1.4 private review document'
        private_binaries = []
        private_json = []
        telegram_uploads = []

        def put_binary(path, data, message):
            private_binaries.append((path, data))

        with patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123'), \
             patch.object(content_agent, 'tg_upload',
                          side_effect=lambda *args, **kwargs: telegram_uploads.append((args, kwargs)) or {'ok': True}), \
             patch.object(content_agent, 'tg_send'), \
             patch.object(private_intake, 'extract_text', return_value='متن استخراج‌شده از سند'):
            processed = private_intake.process_private_upload(
                {'chat': {'id': 123}, 'document': {'file_id': 'file-1', 'file_name': 'lesson.pdf'}},
                {}, lambda file_id: document_bytes, lambda data, name: '',
                lambda source, transcript: valid_article(), lambda path: '',
                lambda path, value, message: private_json.append((path, value)),
                lambda *args, **kwargs: None, {},
                put_binary=put_binary,
                preview_package_fn=content_agent.preview_package,
            )

        self.assertTrue(processed)
        draft = next(value for path, value in private_json if path.startswith('content-control/drafts/'))
        self.assertEqual(draft['source']['media_type'], 'document')
        self.assertTrue(draft['source']['preview_path'].endswith('.pdf'))
        self.assertEqual(private_binaries[0][1], document_bytes)
        self.assertEqual(telegram_uploads[0][0][:2], ('sendDocument', 'document'))
        self.assertEqual(telegram_uploads[0][0][3], document_bytes)

    def test_transient_download_and_generation_failures_are_retryable(self):
        with self.assertRaises(private_intake.RetryableIntakeError):
            private_intake.process_private_upload(
                {'chat': {'id': 123}, 'document': {'file_id': 'file-1', 'file_name': 'lesson.pdf'}},
                {}, lambda file_id: (_ for _ in ()).throw(TimeoutError()),
                lambda data, name: '', lambda source, transcript: {}, lambda path: '',
                lambda path, value, message: None,
                lambda *args, **kwargs: None, {})

        with self.assertRaises(private_intake.RetryableIntakeError):
            private_intake.process_private_upload(
                {'chat': {'id': 123}, 'text': 'متن آموزشی'}, {},
                lambda file_id: b'', lambda data, name: '',
                lambda source, transcript: None, lambda path: '',
                lambda path, value, message: None,
                lambda *args, **kwargs: None, {})

    def test_persian_tts_uses_configured_voice_and_preserves_normalized_input(self):
        observed = {}

        class FakeCommunicate:
            def __init__(self, text, voice, rate, pitch):
                observed.update(text=text, voice=voice, rate=rate, pitch=pitch)

            async def stream(self):
                yield {'type': 'audio', 'data': b'fake-mp3'}

        with patch.dict(sys.modules, {'edge_tts': types.SimpleNamespace(Communicate=FakeCommunicate)}):
            audio = assistant_tts.synthesize_fa('Forex LIT، مدیریت ریسک.')

        self.assertEqual(audio.read(), b'fake-mp3')
        self.assertIn('فارکس ال آی تی', observed['text'])
        self.assertEqual(observed['voice'], 'fa-IR-DilaraNeural')
        self.assertEqual(observed['rate'], '-4%')
        self.assertEqual(observed['pitch'], '+1Hz')

    def test_public_copy_removes_private_inputs_and_preview_paths(self):
        package = {
            'status': 'published',
            'source': {
                'text': 'raw user text', 'transcript': 'raw transcript',
                'ocr_text': 'private OCR', 'image_analysis': 'private analysis',
                'preview_path': 'content-control/previews/media/secret.jpg',
                'media_path': 'media/approved/final.jpg',
                'media_url': 'https://mbms-1356.github.io/forexin-site-/media/approved/final.jpg?token=private',
                'url': 'https://t.me/example/123?token=private', 'private_secret': 'must not escape',
            },
            'review': {'preview_audio_path': 'content-control/previews/secret.mp3'},
            'short_video': {'preview_path': 'content-control/previews/secret.mp4',
                            'url': 'https://mbms-1356.github.io/forexin-site-/reels/final.mp4?token=private',
                            'internal_job': 'private-job'},
            'podcast': {'script': 'approved script', 'audio_url': 'https://mbms-1356.github.io/forexin-site-/podcasts/final.mp3?token=private',
                        'private_preview': 'content-control/previews/secret.mp3'},
            'visuals': {'assets': {'private': {'path': 'content-control/previews/secret.jpg'}}},
            'publishing': {'approved_by': 'private-chat-id', 'telegram_photo_sent': True},
            'status_history': [{'by': 'private-chat-id'}], 'private_secret': 'must not escape',
            'article': {'title': 'approved article', 'private_note': 'must not escape'},
        }
        public = content_agent.approved_public_copy(package)
        self.assertEqual(public['article']['title'], 'approved article')
        self.assertEqual(public['source']['media_path'], 'media/approved/final.jpg')
        self.assertEqual(public['source']['url'], 'https://t.me/example/123')
        self.assertEqual(public['source']['media_url'], 'https://mbms-1356.github.io/forexin-site-/media/approved/final.jpg')
        self.assertEqual(public['short_video']['url'], 'https://mbms-1356.github.io/forexin-site-/reels/final.mp4')
        for private_key in ('text', 'transcript', 'ocr_text', 'image_analysis', 'preview_path'):
            self.assertNotIn(private_key, public['source'])
        self.assertNotIn('private_secret', public['source'])
        self.assertNotIn('review', public)
        self.assertNotIn('visuals', public)
        self.assertNotIn('publishing', public)
        self.assertNotIn('status_history', public)
        self.assertNotIn('private_secret', public)
        self.assertNotIn('private_note', public['article'])
        self.assertNotIn('preview_path', public['short_video'])
        self.assertNotIn('internal_job', public['short_video'])
        self.assertEqual(public['podcast']['audio_url'], 'https://mbms-1356.github.io/forexin-site-/podcasts/final.mp3')
        legacy = content_agent.approved_public_copy({
            'status': 'published',
            'source': {'media_path': 'content-control/previews/media/legacy-secret.jpg'},
        })
        self.assertNotIn('media_path', legacy['source'])
        self.assertIn('raw user text', package['source']['text'])

    def test_real_scored_package_can_pass_complete_quality_gate(self):
        article = {
            'title': 'مدیریت ریسک در معامله',
            'description': 'روش آموزشی برای تعریف ریسک پیش از تصمیم‌گیری.',
            'excerpt': 'پیش از هر تصمیم، اندازه ریسک و نقطه خروج را در ژورنال ثبت کنید.',
            'keywords': ['ریسک', 'فارکس', 'ژورنال'],
            'body': ['بخش یک', 'بخش دو', 'بخش سه'],
            'podcast_script': 'این محتوا صرفاً آموزشی است و توصیه معاملاتی یا تضمین سود نیست.',
            'reel_script': 'یک توضیح آموزشی کامل درباره مدیریت ریسک.',
        }
        package = content_agent.make_package(article, 'https://t.me/example/1?single=1', 'متن ورودی')
        package['source']['media_type'] = 'image'
        package['source']['preview_path'] = 'content-control/previews/media/staged-cover.jpg'
        package['source']['review_asset_verified'] = True
        content_agent.score_package(package)
        self.assertTrue(content_agent.set_status(package, 'approved', '123')['status'] == 'approved')
        self.assertFalse(package['quality']['needs_review'])

    def test_text_only_package_needs_real_cover_before_approval(self):
        article = {
            'title': 'مدیریت ریسک در معامله',
            'description': 'روش آموزشی برای تعریف ریسک پیش از تصمیم‌گیری.',
            'excerpt': 'پیش از هر تصمیم، اندازه ریسک و نقطه خروج را در ژورنال ثبت کنید.',
            'keywords': ['ریسک', 'فارکس', 'ژورنال'],
            'body': ['بخش یک', 'بخش دو', 'بخش سه'],
            'podcast_script': 'این محتوا صرفاً آموزشی است و توصیه معاملاتی یا تضمین سود نیست.',
            'reel_script': 'یک توضیح آموزشی کامل درباره مدیریت ریسک.',
        }
        package = content_agent.make_package(article, 'https://t.me/example/2', 'متن ورودی')
        package['visuals']['cover_path'] = 'content-control/previews/cover.jpg'
        package['visuals']['cover_url'] = 'not-a-valid-image-url'
        content_agent.score_package(package)
        self.assertFalse(package['quality']['audit']['checks']['cover'])
        self.assertTrue(package['quality']['needs_review'])
        with self.assertRaisesRegex(ValueError, 'quality gate'):
            content_agent.set_status(package, 'approved', '123')

    def test_text_only_package_without_declared_cover_is_not_blocked_for_missing_cover(self):
        package = content_agent.make_package(valid_article(), 'https://t.me/example/3', 'متن ورودی')
        content_agent.score_package(package)
        self.assertTrue(package['quality']['audit']['checks']['cover'])
        self.assertFalse(any('تصویر واقعی کاور' in warning
                             for warning in package['quality']['audit']['warnings']))

    def test_financial_claims_are_audited_in_podcast_reel_hooks_and_captions(self):
        mutations = (
            ('podcast', lambda package: package['podcast'].__setitem__(
                'script', package['podcast']['script'] + ' سود تضمینی')),
            ('reel', lambda package: package['short_video'].__setitem__(
                'script', package['short_video']['script'] + ' سود تضمینی')),
            ('hook', lambda package: package['short_video']['hooks'].__setitem__(
                0, 'سود تضمینی')),
            ('caption', lambda package: package['platforms']['instagram'].__setitem__(
                'caption', package['platforms']['instagram']['caption'] + '\nسود تضمینی')),
        )
        for label, mutate in mutations:
            with self.subTest(output=label):
                package = content_agent.make_package(valid_article(), 'https://t.me/example/4', 'متن ورودی')
                mutate(package)
                audit = quality_gate.audit_package(package)
                self.assertTrue(audit['violations'])

    def test_staged_video_is_checked_from_bytes_and_remote_path_requires_ffprobe_result(self):
        package = {
            'source': {}, 'review': {}, 'visuals': {},
            'short_video': {'preview_path': 'content-control/previews/generated/reel.mp4'},
        }
        with patch.object(content_agent, 'gh_binary', return_value=b'staged-video'), \
             patch.object(content_agent, 'verify_video_bytes',
                          return_value={'checked': True, 'valid': False}) as probe:
            with self.assertRaisesRegex(ValueError, 'technical validation'):
                content_agent._verify_private_assets(package)
        probe.assert_called_once_with(b'staged-video')

        article = valid_article()
        remote_package = content_agent.make_package(article, 'https://t.me/example/5', 'متن ورودی')
        remote_package['short_video']['preview_path'] = 'content-control/previews/generated/reel.mp4'
        content_agent.score_package(remote_package)
        self.assertFalse(remote_package['quality']['audit']['checks']['video_technical'])
        remote_package['short_video']['technical_check'] = {'checked': True, 'valid': True}
        content_agent.score_package(remote_package)
        self.assertTrue(remote_package['quality']['audit']['checks']['video_technical'])

    def test_private_asset_gate_rejects_missing_and_fake_images(self):
        package = {
            'source': {'media_type': 'image', 'preview_path': 'content-control/previews/photo.jpg'},
            'review': {}, 'short_video': {}, 'visuals': {},
        }
        with patch.object(content_agent, 'gh_binary', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'source media is unavailable'):
                content_agent._verify_private_assets(package)

        with patch.object(content_agent, 'gh_binary', return_value=b'not-an-image'), \
             patch.object(content_agent, 'verify_image_bytes', return_value=False):
            with self.assertRaisesRegex(ValueError, 'not a valid image'):
                content_agent._verify_private_assets(package)

    def test_private_staging_reads_do_not_fall_back_to_public_pat(self):
        with patch.object(content_agent, 'STAGING_PAT', ''), \
             patch.object(content_agent, 'PAT', 'public-repository-token'), \
             patch.object(content_agent, 'http') as request:
            self.assertEqual(content_agent.gh_text('content-control/drafts/private.json',
                                                    content_agent.SITE_REPO), '')
            with self.assertRaisesRegex(RuntimeError, 'credential is not configured'):
                content_agent.gh_put('content-control/drafts/private.json', '{}', 'test',
                                     content_agent.DRAFT_REPO, token='')
        request.assert_not_called()

    def test_large_private_binary_uses_raw_contents_response(self):
        payload = b'x' * (2 * 1024 * 1024)
        with patch.object(content_agent, 'STAGING_PAT', 'staging-test-token'), \
             patch.object(content_agent, 'gh_json', return_value={'download_url': None}), \
             patch.object(content_agent, 'http', return_value=payload) as request:
            result = content_agent.gh_binary('content-control/previews/big.mp4',
                                             content_agent.DRAFT_REPO)
        self.assertEqual(result, payload)
        self.assertEqual(request.call_args.kwargs['headers']['Accept'], 'application/vnd.github.raw')

    def test_draft_keyboard_has_no_public_github_links(self):
        markup = content_agent.draft_keyboard({'id': 'draft-1', 'status': 'draft'}, admin=True)
        buttons = [button for row in markup['inline_keyboard'] for button in row]
        self.assertTrue(all('url' not in button for button in buttons))
        self.assertEqual({button.get('callback_data', '').split(':')[0] for button in buttons},
                         {'view', 'approve', 'reject'})

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_quality_gate_runs_before_any_publication(self):
        package = {
            'id': 'blocked-draft', 'status': 'draft',
            'quality': {'blocked': True, 'audit': {'warnings': ['missing required disclosure']}},
            'article': {'title': 'blocked'},
        }
        published = Mock()
        tg = Mock(return_value={'ok': True})
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(package)), \
             patch.object(content_agent, 'tg', tg), \
             patch.object(content_agent, 'tg_send') as send_message, \
             patch.object(content_agent, 'save_public_package') as public_save, \
             patch.object(content_agent, 'save_private_package'), \
             patch.object(content_agent, 'publish_approved_package', published):
            content_agent.process_once([{
                'update_id': 7,
                'callback_query': {
                    'id': 'callback-7',
                    'from': {'id': 123},
                    'message': {'chat': {'id': 123, 'type': 'private'}},
                    'data': 'approve:blocked-draft',
                },
            }])
        published.assert_not_called()
        public_save.assert_not_called()
        self.assertTrue(any(('تأیید متوقف شد' in str(call.args[1])) or ('ثبت بررسی متوقف شد' in str(call.args[1])) for call in send_message.call_args_list))

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_approved_callback_records_review_without_publishing(self):
        package = content_agent.make_package(valid_article(), 'https://t.me/example/approved', 'متن ورودی')
        events = []
        assets = {'source_media': None, 'audio': None, 'reel': None, 'cover': None,
                  'quality_changed': False}
        received_assets = []
        saved_packages = []

        def save_private(value):
            events.append(('private', value.get('status')))
            saved_packages.append(value.copy())

        def publish_website(value, assets=None):
            events.append(('website', value.get('status')))
            received_assets.append(assets)
            value.setdefault('publishing', {})['website'] = 'published'
            return value

        def publish_channel(value, save, assets=None):
            events.append(('channel', value.get('status')))
            received_assets.append(assets)
            value.setdefault('publishing', {})['telegram'] = 'published'
            save(value)
            return value

        def save_public(value):
            events.append(('public', value.get('status')))

        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(package)), \
             patch.object(content_agent, 'tg', return_value={'ok': True}), \
             patch.object(content_agent, 'tg_send'), \
             patch.object(content_agent, 'save_private_package', side_effect=save_private), \
             patch.object(content_agent, '_verify_private_assets', return_value=assets) as verify_assets, \
             patch.object(content_agent, 'publish_approved_package', side_effect=publish_website), \
             patch.object(content_agent, 'publish_channel_package', side_effect=publish_channel), \
             patch.object(content_agent, 'save_public_package', side_effect=save_public):
            content_agent.process_once([{
                'update_id': 9,
                'callback_query': {
                    'id': 'callback-9',
                    'from': {'id': 123},
                    'message': {'chat': {'id': 123, 'type': 'private'}},
                    'data': 'approve:approved-draft',
                },
            }])

        # Manual-delivery contract: approval only records the private review.
        # No website, channel, or public-repo write may happen from the bot.
        self.assertEqual([label for label, _ in events], ['private'])
        self.assertEqual(received_assets, [])
        self.assertEqual(saved_packages[-1].get('status'), 'approved')
        self.assertTrue(saved_packages[-1].get('publishing', {}).get('manual_delivery_only'))
        self.assertEqual(
            saved_packages[-1].get('review', {}).get('state'),
            'reviewed_delivered_in_private_chat',
        )
        verify_assets.assert_called_once()
        self.assertTrue(content_agent.quality_gate_passed(saved_packages[0]))

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_missing_private_image_blocks_callback_before_approval_or_publication(self):
        package = content_agent.make_package(valid_article(), 'https://t.me/example/image', 'متن ورودی')
        package['source'].update({
            'media_type': 'image',
            'preview_path': 'content-control/previews/media/missing.jpg',
        })
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(package)), \
             patch.object(content_agent, 'gh_binary', return_value=None), \
             patch.object(content_agent, 'tg', return_value={'ok': True}), \
             patch.object(content_agent, 'tg_send'), \
             patch.object(content_agent, 'save_private_package'), \
             patch.object(content_agent, 'set_status', wraps=content_agent.set_status) as set_draft_status, \
             patch.object(content_agent, 'publish_approved_package') as website_publish, \
             patch.object(content_agent, 'publish_channel_package') as channel_publish, \
             patch.object(content_agent, 'save_public_package') as public_save:
            content_agent.process_once([{
                'update_id': 70,
                'callback_query': {
                    'id': 'callback-missing-image', 'from': {'id': 123},
                    'message': {'chat': {'id': 123, 'type': 'private'}},
                    'data': 'approve:' + package['id'],
                },
            }])
        set_draft_status.assert_not_called()
        website_publish.assert_not_called()
        channel_publish.assert_not_called()
        public_save.assert_not_called()

    @patch.object(content_agent, 'CONTENT_ADMIN_CHAT_ID', '123')
    def test_rejection_updates_private_state_without_publication(self):
        package = {'id': 'rejected-draft', 'status': 'draft', 'quality': {}, 'article': {'title': 'rejected'}}
        tg = Mock(return_value={'ok': True})
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(package)), \
             patch.object(content_agent, 'tg', tg), \
             patch.object(content_agent, 'tg_send'), \
             patch.object(content_agent, 'save_private_package') as private_save, \
             patch.object(content_agent, 'save_public_package') as public_save, \
             patch.object(content_agent, 'publish_approved_package') as website_publish, \
             patch.object(content_agent, 'publish_channel_package') as channel_publish:
            content_agent.process_once([{
                'update_id': 8,
                'callback_query': {
                    'id': 'callback-8',
                    'from': {'id': 123},
                    'message': {'chat': {'id': 123, 'type': 'private'}},
                    'data': 'reject:rejected-draft',
                },
            }])
        private_save.assert_called_once()
        self.assertEqual(private_save.call_args.args[0]['status'], 'rejected')
        self.assertNotIn('approved_by', private_save.call_args.args[0].get('publishing', {}))
        self.assertNotIn('approved_at', private_save.call_args.args[0].get('publishing', {}))
        public_save.assert_not_called()
        website_publish.assert_not_called()
        channel_publish.assert_not_called()

    def test_callback_rejects_group_and_non_owner_even_if_chat_check_passes(self):
        for chat, user in (
            ({'id': 123, 'type': 'private'}, 456),
            ({'id': -10042, 'type': 'supergroup'}, 123),
        ):
            with self.subTest(chat=chat, user=user), \
                 patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
                 patch.object(content_agent, 'state_save'), \
                 patch.object(content_agent, 'is_content_admin', return_value=True), \
                 patch.object(content_agent, 'tg', return_value={'ok': True}), \
                 patch.object(content_agent, 'tg_send') as send_message, \
                 patch.object(content_agent, 'gh_text') as fetch_draft, \
                 patch.object(content_agent, 'publish_approved_package') as publish:
                content_agent.process_once([{
                    'update_id': 12,
                    'callback_query': {
                        'id': 'callback-unauthorized', 'from': {'id': user},
                        'message': {'chat': chat}, 'data': 'approve:private-draft',
                    },
                }])
                publish.assert_not_called()
                fetch_draft.assert_not_called()
                self.assertTrue(any('فقط برای مدیر' in str(call.args[1])
                                    for call in send_message.call_args_list))

    def test_public_publish_helpers_require_approval_and_clear_quality_gate(self):
        with patch.object(content_agent, 'gh_put') as public_write, \
             patch.object(content_agent, 'tg') as channel_send:
            for package in (
                {'status': 'draft', 'quality': {}},
                {'status': 'approved', 'quality': {'blocked': True}},
                {'status': 'approved', 'quality': {'score': 100, 'blocked': False,
                    'needs_review': False, 'audit': {'passed': True, 'blocked': False,
                    'checks': {'risk_notice': True}}}},
            ):
                with self.subTest(package=package):
                    with self.assertRaises(ValueError):
                        content_agent.publish_approved_package(package)
                    with self.assertRaises(ValueError):
                        content_agent.publish_channel_package(package, lambda value: None)
                    with self.assertRaises(ValueError):
                        content_agent.set_status(dict(package), 'approved', '123')
                    with self.assertRaises(ValueError):
                        content_agent.save_public_package(package)
        public_write.assert_not_called()
        channel_send.assert_not_called()

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_tg_upload_explicit_rejection_raises_when_requested(self):
        rejection = json.dumps({'ok': False, 'description': 'file is too large'}).encode()
        with patch.object(content_agent, 'http', return_value=rejection) as request:
            with self.assertRaisesRegex(RuntimeError, 'rejected media upload'):
                content_agent.tg_upload('sendDocument', 'document', 'draft.pdf',
                                         b'pdf-bytes', 123, raise_errors=True)
        request.assert_called_once()

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_approved_channel_delivery_tracks_each_asset(self):
        package = {
            'id': 'package-2', 'slug': 'risk-basics', 'status': 'approved',
            'quality': passing_quality(),
            'source': {'preview_path': 'private/image.jpg'},
            'review': {'preview_audio_path': 'private/audio.mp3'},
            'short_video': {'preview_path': 'private/reel.mp4'},
            'platforms': {'telegram': {'text': 'متن کپشن آموزشی'}} ,
            'publishing': {'telegram_text_chunks_sent': []},
        }
        saved = []
        uploaded = []
        assets = {'source_media': b'validated-image', 'audio': b'validated-audio',
                  'reel': b'validated-video', 'cover': None, 'quality_changed': False}
        with patch.object(content_agent, 'tg_upload', side_effect=lambda method, *args, **kwargs: uploaded.append(method) or {'ok': True}), \
             patch.object(content_agent, 'tg', return_value={'ok': True}):
            result = content_agent.publish_channel_package(
                package, lambda value: saved.append(value.copy()), assets=assets)
        self.assertEqual(result['publishing']['telegram'], 'published')
        self.assertTrue(result['publishing']['telegram_photo_sent'])
        self.assertTrue(result['publishing']['telegram_audio_sent'])
        self.assertTrue(result['publishing']['telegram_video_sent'])
        self.assertEqual(uploaded, ['sendPhoto', 'sendAudio', 'sendVideo'])
        self.assertGreaterEqual(len(saved), 3)

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_channel_retry_skips_assets_already_recorded_as_sent(self):
        package = {
            'id': 'package-3', 'slug': 'risk-basics', 'status': 'approved',
            'quality': passing_quality(),
            'source': {'preview_path': 'private/image.jpg'},
            'review': {'preview_audio_path': 'private/audio.mp3'},
            'short_video': {'preview_path': 'private/reel.mp4'},
            'platforms': {'telegram': {'text': 'متن کپشن آموزشی'}},
            'publishing': {
                'telegram_photo_sent': True,
                'telegram_text_chunks_sent': [0],
                'telegram_audio_sent': True,
                'telegram_video_sent': False,
            },
        }
        uploaded = []
        assets = {'source_media': b'validated-image', 'audio': b'validated-audio',
                  'reel': b'validated-video', 'cover': None, 'quality_changed': False}
        with patch.object(content_agent, 'tg_upload', side_effect=lambda method, *args, **kwargs: uploaded.append(method) or {'ok': True}), \
             patch.object(content_agent, 'tg') as send_text:
            result = content_agent.publish_channel_package(package, lambda value: None, assets=assets)
        self.assertEqual(uploaded, ['sendVideo'])
        send_text.assert_not_called()
        self.assertTrue(result['publishing']['telegram_photo_sent'])
        self.assertTrue(result['publishing']['telegram_audio_sent'])
        self.assertTrue(result['publishing']['telegram_video_sent'])

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_source_audio_video_and_document_use_matching_telegram_methods(self):
        for media_type, path, expected_method, expected_field in (
            ('audio', 'private/source.mp3', 'sendAudio', 'audio'),
            ('audio', 'private/source.ogg', 'sendVoice', 'voice'),
            ('video', 'private/source.mp4', 'sendVideo', 'video'),
            ('document', 'private/source.pdf', 'sendDocument', 'document'),
        ):
            with self.subTest(media_type=media_type, path=path):
                package = {
                    'id': 'source-package', 'slug': 'source-package', 'status': 'approved',
                    'quality': passing_quality(),
                    'source': {'media_type': media_type, 'preview_path': path},
                    'platforms': {'telegram': {'text': 'متن آموزشی برای انتشار'}},
                }
                calls = []
                assets = {'source_media': b'validated-source-bytes', 'audio': None,
                          'reel': None, 'cover': None, 'quality_changed': False}
                with patch.object(content_agent, 'tg_upload',
                                  side_effect=lambda method, field, *args, **kwargs:
                                  calls.append((method, field)) or {'ok': True}), \
                     patch.object(content_agent, 'tg') as send_text:
                    content_agent.publish_channel_package(package, lambda value: None, assets=assets)
                self.assertEqual(calls, [(expected_method, expected_field)])
                send_text.assert_not_called()

    def test_tts_markdown_link_target_is_removed_before_standalone_urls(self):
        normalized = assistant_tts._speech_text(
            'برای [راهنمای کامل](https://example.com/راهنما) و اطلاعات بیشتر https://t.me/example')
        self.assertIn('راهنمای کامل', normalized)
        self.assertNotIn('example.com', normalized)
        self.assertNotIn('t.me', normalized)
        self.assertEqual(normalized.count('لینک'), 1)

    def test_speech_normalization_is_readable_and_keeps_full_input(self):
        long_text = ('Forex LIT, مدیریت ریسک. ' * 800) + ' https://example.com'
        normalized = content_agent.normalize_fa_speech(long_text)
        self.assertIn('فارکس', normalized)
        self.assertIn('ال آی تی', normalized)
        self.assertNotIn('https://', normalized)
        self.assertGreater(len(normalized), 14000)
        self.assertEqual(assistant_tts._speech_text('Forex LIT'), 'فارکس ال آی تی')


class SessionCatchupTests(unittest.TestCase):
    def test_session_within_five_minute_window_is_published_once(self):
        now = datetime(2026, 12, 7, 13, 0, tzinfo=session_publisher.TEHRAN)
        event_time = now - timedelta(minutes=2)
        sent = []
        saved = []

        def fake_load(path, default):
            return {'london_open': {'body': 'متن اعلان لندن', 'title': 'لندن'}} if path == session_publisher.CONTENT_PATH else {}

        with patch.object(session_publisher, 'TOKEN', 'test-token'), \
             patch.object(session_publisher, 'load_json', side_effect=fake_load), \
             patch.object(session_publisher, 'publish_daily_message', return_value=False), \
             patch.object(session_publisher, 'publish_economic_calendar', return_value=False), \
             patch.object(session_publisher, 'any_market_open', return_value=True), \
             patch.object(session_publisher, 'event_market_open', return_value=True), \
             patch.object(session_publisher, 'event_instances', return_value=[('london_open', 'لندن', event_time)]), \
             patch.object(session_publisher, 'send_event_card', side_effect=lambda key, text: sent.append((key, text))), \
             patch.object(session_publisher, 'save_state', side_effect=lambda state: saved.append(json.loads(json.dumps(state)))):
            published = session_publisher.run_once(now)

        self.assertEqual(published, ['london_open:' + event_time.date().isoformat()])
        self.assertEqual(len(sent), 1)
        self.assertNotIn('تأخیر', sent[0][1])
        event_id = 'london_open:' + event_time.date().isoformat()
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0][event_id]['status'], 'intent')
        self.assertEqual(saved[1][event_id]['status'], 'sent')

    def test_successful_session_state_is_saved_before_a_later_send_fails(self):
        now = datetime(2026, 12, 7, 13, 0, tzinfo=session_publisher.TEHRAN)
        first_time = now - timedelta(minutes=1)
        second_time = now - timedelta(minutes=2)
        sent = []
        saved = []

        def fake_load(path, default):
            if path == session_publisher.CONTENT_PATH:
                return {
                    'london_open': {'body': 'متن لندن', 'title': 'لندن'},
                    'frankfurt_open': {'body': 'متن فرانکفورت', 'title': 'فرانکفورت'},
                }
            return {}

        def send_then_fail(key, text):
            sent.append(key)
            if key == 'frankfurt_open':
                raise RuntimeError('simulated Telegram failure')

        with patch.object(session_publisher, 'TOKEN', 'test-token'), \
             patch.object(session_publisher, 'load_json', side_effect=fake_load), \
             patch.object(session_publisher, 'publish_daily_message', return_value=False), \
             patch.object(session_publisher, 'publish_economic_calendar', return_value=False), \
             patch.object(session_publisher, 'any_market_open', return_value=True), \
             patch.object(session_publisher, 'event_market_open', return_value=True), \
             patch.object(session_publisher, 'event_instances', return_value=[
                 ('london_open', 'لندن', first_time),
                 ('frankfurt_open', 'فرانکفورت', second_time),
             ]), \
             patch.object(session_publisher, 'send_event_card', side_effect=send_then_fail), \
             patch.object(session_publisher, 'save_state', side_effect=lambda state: saved.append(json.loads(json.dumps(state)))):
            with self.assertRaisesRegex(RuntimeError, 'simulated Telegram failure'):
                session_publisher.run_once(now)

        self.assertEqual(sent, ['london_open', 'frankfurt_open'])
        first_id = 'london_open:' + first_time.date().isoformat()
        second_id = 'frankfurt_open:' + second_time.date().isoformat()
        self.assertEqual(len(saved), 4)
        self.assertEqual(saved[0][first_id]['status'], 'intent')
        self.assertEqual(saved[1][first_id]['status'], 'sent')
        self.assertEqual(saved[2][second_id]['status'], 'intent')
        self.assertEqual(saved[3][second_id]['status'], 'unknown')

    def test_successful_telegram_send_with_failed_sent_checkpoint_is_not_replayed(self):
        now = datetime(2026, 12, 7, 13, 0, tzinfo=session_publisher.TEHRAN)
        event_time = now - timedelta(minutes=1)
        sent = []
        saved_attempts = []

        def fake_load(path, default):
            return {'london_open': {'body': 'متن لندن', 'title': 'لندن'}} if path == session_publisher.CONTENT_PATH else {}

        def save_then_fail_after_send(state):
            saved_attempts.append(json.loads(json.dumps(state)))
            if len(saved_attempts) == 2:
                raise RuntimeError('remote state checkpoint failed')

        with patch.object(session_publisher, 'TOKEN', 'test-token'), \
             patch.object(session_publisher, 'load_json', side_effect=fake_load), \
             patch.object(session_publisher, 'publish_daily_message', return_value=False), \
             patch.object(session_publisher, 'publish_economic_calendar', return_value=False), \
             patch.object(session_publisher, 'any_market_open', return_value=True), \
             patch.object(session_publisher, 'event_market_open', return_value=True), \
             patch.object(session_publisher, 'event_instances', return_value=[('london_open', 'لندن', event_time)]), \
             patch.object(session_publisher, 'send_event_card', side_effect=lambda key, text: sent.append(key)), \
             patch.object(session_publisher, 'save_state', side_effect=save_then_fail_after_send):
            with self.assertRaisesRegex(RuntimeError, 'remote state checkpoint failed'):
                session_publisher.run_once(now)

        event_id = 'london_open:' + event_time.date().isoformat()
        self.assertEqual(sent, ['london_open'])
        self.assertEqual(saved_attempts[0][event_id]['status'], 'intent')
        self.assertEqual(saved_attempts[1][event_id]['status'], 'sent')
        retry_send = Mock()
        self.assertFalse(session_publisher._publish_once(event_id, 'لندن', saved_attempts[0], now, retry_send))
        retry_send.assert_not_called()

    def test_session_older_than_short_grace_window_is_not_published(self):
        now = datetime(2026, 12, 7, 13, 0, tzinfo=session_publisher.TEHRAN)
        event_time = now - timedelta(minutes=session_publisher.SESSION_GRACE_MINUTES + 1)
        sent = []

        def fake_load(path, default):
            return {'london_open': {'body': 'متن اعلان لندن', 'title': 'لندن'}} if path == session_publisher.CONTENT_PATH else {}

        with patch.object(session_publisher, 'TOKEN', 'test-token'), \
             patch.object(session_publisher, 'load_json', side_effect=fake_load), \
             patch.object(session_publisher, 'publish_daily_message', return_value=False), \
             patch.object(session_publisher, 'publish_economic_calendar', return_value=False), \
             patch.object(session_publisher, 'any_market_open', return_value=True), \
             patch.object(session_publisher, 'event_instances', return_value=[('london_open', 'لندن', event_time)]), \
             patch.object(session_publisher, 'send_event_card', side_effect=lambda key, text: sent.append((key, text))), \
             patch.object(session_publisher, 'save_state'):
            session_publisher.run_once(now)

        self.assertEqual(sent, [])

    def test_market_holiday_suppresses_daily_news_and_session_notices(self):
        now = datetime(2026, 12, 25, 9, 0, tzinfo=session_publisher.TEHRAN)
        with patch.object(session_publisher, 'TOKEN', 'test-token'), \
             patch.object(session_publisher, 'any_market_open', return_value=False), \
             patch.object(session_publisher, 'publish_daily_message') as daily, \
             patch.object(session_publisher, 'publish_economic_calendar') as calendar:
            self.assertEqual(session_publisher.run_once(now), [])

        daily.assert_not_called()
        calendar.assert_not_called()

    def test_session_checks_its_own_exchange_calendar(self):
        event_time = datetime(2026, 12, 24, 11, 30, tzinfo=session_publisher.TEHRAN)
        with patch.object(session_publisher, 'is_market_session',
                          side_effect=lambda market, day: market == 'XLON') as check:
            self.assertFalse(session_publisher.event_market_open('frankfurt_open', event_time))
            self.assertTrue(session_publisher.event_market_open('london_open', event_time))

        self.assertEqual([call.args[0] for call in check.call_args_list], ['XETR', 'XLON'])

    def test_exchange_calendars_apply_market_specific_holidays(self):
        christmas_eve = datetime(2026, 12, 24).date()
        christmas_day = datetime(2026, 12, 25).date()
        self.assertFalse(session_publisher.is_market_session('XETR', christmas_eve))
        self.assertTrue(session_publisher.is_market_session('XLON', christmas_eve))
        self.assertTrue(session_publisher.is_market_session('XNYS', christmas_eve))
        for market in ('XETR', 'XLON', 'XNYS'):
            self.assertFalse(session_publisher.is_market_session(market, christmas_day))
        self.assertFalse(session_publisher.is_market_session('XNYS', datetime(2030, 12, 25).date()))

    def test_economic_calendar_includes_high_and_medium_offset_events_once(self):
        now = datetime(2026, 12, 7, 8, 1, tzinfo=session_publisher.TEHRAN)
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = [
            {'country': 'USD', 'title': 'CPI & PCE', 'impact': 'High',
             'date': '2026-12-07T09:30:00-05:00'},
            {'country': 'EUR', 'title': 'Survey', 'impact': 'Medium',
             'date': '2026-12-07T11:00:00Z'},
            {'country': 'USD', 'title': 'Low event', 'impact': 'Low',
             'date': '2026-12-07T12:00:00Z'},
        ]
        sent = []
        state = {}

        with patch.object(session_publisher, '_NEWS_CACHE',
                          {'date': None, 'fetched_at': 0.0, 'rows': None}), \
             patch.object(session_publisher.requests, 'get', return_value=response) as fetch, \
             patch.object(session_publisher, 'send_message', side_effect=sent.append), \
             patch.object(session_publisher, 'save_state'):
            self.assertTrue(session_publisher.publish_economic_calendar(now, state))
            self.assertFalse(session_publisher.publish_economic_calendar(now, state))

        self.assertEqual(len(sent), 1)
        self.assertIn('تقویم اقتصادی امروز', sent[0])
        self.assertIn('CPI &amp; PCE', sent[0])
        self.assertIn('18:00', sent[0])
        self.assertIn('Survey', sent[0])
        self.assertNotIn('Low event', sent[0])
        fetch.assert_called_once()


class InvitePolicyTests(unittest.TestCase):
    def test_admin_authorization_fails_closed_without_explicit_configuration(self):
        self.assertFalse(invite_policy.is_admin_user(12345, None))
        self.assertFalse(invite_policy.is_admin_user(12345, 'not-a-number'))
        self.assertTrue(invite_policy.is_admin_user(12345, '12345'))
        self.assertFalse(invite_policy.is_admin_user(54321, 12345))

    def test_referrals_count_unique_members_without_persisting_raw_ids(self):
        record = {'count': 0, 'ok': False}
        secret = 'unit-test-secret'
        self.assertTrue(invite_policy.record_unique_invitee(record, 100, 200, secret))
        self.assertFalse(invite_policy.record_unique_invitee(record, 100, 200, secret))
        self.assertTrue(invite_policy.record_unique_invitee(record, 100, 201, secret))
        self.assertFalse(invite_policy.record_unique_invitee(record, 100, 202, secret))
        self.assertFalse(invite_policy.record_unique_invitee(record, 100, 100, secret))
        self.assertEqual(record['count'], 2)
        self.assertEqual(len(record['member_hashes']), 2)
        self.assertTrue(all(len(value) == 64 for value in record['member_hashes']))
        self.assertNotIn('200', record['member_hashes'])


if __name__ == '__main__':
    unittest.main()
