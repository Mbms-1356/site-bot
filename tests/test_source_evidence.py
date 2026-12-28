import io
import shutil
import subprocess
import unittest
from unittest.mock import patch

from PIL import Image

import brand_logo
import cover_generator
import file_intake
import platform_assets
import private_intake
import source_analysis


def _jpeg_bytes(size=(900, 500), color=(18, 80, 64)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='JPEG', quality=88)
    return buf.getvalue()


def _branded_jpeg_bytes(size=(1000, 600), color=(25, 70, 55)):
    plain = Image.new('RGB', size, color)
    branded = brand_logo.overlay_on_pil_image(plain, corner='top-left', fraction=0.17)
    buf = io.BytesIO()
    branded.convert('RGB').save(buf, format='JPEG', quality=90)
    return buf.getvalue()


class EvidenceBriefTests(unittest.TestCase):
    def test_brief_keeps_confirmed_and_uncertain_separate(self):
        brief = source_analysis.build_evidence(
            kind='image', caption='تحلیل امروز بازار',
            ocr_text='متن نمودار خوانا است. این بخش ناخوانا است.',
            visual_analysis='نمودار خطی در تصویر دیده می‌شود.')
        self.assertEqual(brief['kind'], 'image')
        self.assertTrue(brief['confirmed'])
        self.assertTrue(any('نامطمئن' in item for item in brief['uncertain']))
        self.assertTrue(brief['topic_hints'])
        block = brief['prompt_block']
        self.assertIn('لایه شواهد ورودی', block)
        self.assertIn('موضوع دیگری قاطی نکن', block)
        self.assertIn('چیزی که در شواهد نیست', block)

    def test_attach_evidence_stores_compact_summary(self):
        brief = source_analysis.build_evidence(
            kind='document', extracted_text='مدیریت ریسک یعنی تعیین حد ضرر پیش از ورود.')
        package = {'source': {}}
        source_analysis.attach_evidence(package, brief)
        evidence = package['source']['evidence']
        self.assertEqual(evidence['kind'], 'document')
        self.assertFalse(evidence['has_brand_logo'])
        self.assertLessEqual(len(evidence['topic_hints']), 3)
        self.assertNotIn('prompt_block', evidence)

    def test_brand_logo_brief_detects_branded_image(self):
        if not brand_logo.logo_available():
            self.skipTest('brand logo asset missing')
        brief = source_analysis.build_evidence(kind='image', ocr_text='متن آموزشی',
                                               image_bytes=_branded_jpeg_bytes())
        self.assertTrue(brief['has_brand_logo'])
        plain_brief = source_analysis.build_evidence(kind='image', ocr_text='متن آموزشی',
                                                     image_bytes=_jpeg_bytes())
        self.assertFalse(plain_brief['has_brand_logo'])


class CoverGlyphTests(unittest.TestCase):
    def test_cover_text_has_no_box_glyphs(self):
        cleaned = cover_generator._clean_cover_text('سناریو + ریسک؟ (مثال) … آماده‌ای؟')
        for bad in ('…', '(', ')', '—', '–'):
            self.assertNotIn(bad, cleaned)
        # ؟ exists in both fonts and must be kept; '+' is spaced, not fused.
        self.assertIn('؟', cleaned)
        self.assertNotIn('+', cleaned)
        self.assertIn('۔۔۔', cleaned)  # Kufi lacks '.', Arabic full-stop instead

    def test_local_cover_renders_with_dirty_title(self):
        data = cover_generator.generate_cover_local(
            'تحلیل بازار + سناریو؟ (امروز) … با مدیریت ریسک کامل')
        self.assertTrue(data.startswith(b'\xff\xd8'))
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))


class PlatformAssetTests(unittest.TestCase):
    def test_all_platform_sizes_are_exact(self):
        rendered = platform_assets.render_platform_set(_jpeg_bytes((1600, 900)))
        self.assertEqual(set(rendered), set(platform_assets.PLATFORM_SIZES))
        for name, (width, height) in platform_assets.PLATFORM_SIZES.items():
            img = Image.open(io.BytesIO(rendered[name]))
            self.assertEqual(img.size, (width, height), name)

    def test_branded_source_gets_no_second_logo_overlay(self):
        if not brand_logo.logo_available():
            self.skipTest('brand logo asset missing')
        data = _branded_jpeg_bytes((1200, 800), (20, 75, 58))
        rendered = platform_assets.render_platform_set(data, source_has_logo=True)
        self.assertTrue(rendered)
        # With the source flag set, the render path must skip overlay entirely.
        with patch.object(brand_logo, 'overlay_on_pil_image',
                          wraps=brand_logo.overlay_on_pil_image) as overlay:
            platform_assets.render_platform_image(data, 1080, 1080,
                                                  source_has_logo=True)
        overlay.assert_not_called()


class FileIntakeTests(unittest.TestCase):
    def test_scanned_pdf_falls_back_to_ocr(self):
        fake_pdf = b'%PDF-1.4 scanned placeholder'
        with patch.object(file_intake, 'ocr_pdf_pages',
                          return_value='متن OCR شده سند اسکن‌شده') as ocr:
            text = file_intake.extract_text(fake_pdf, 'scan.pdf')
        ocr.assert_called_once()
        self.assertIn('OCR', text)

    def test_video_frames_extracts_frames_from_generated_video(self):
        if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
            self.skipTest('ffmpeg/ffprobe unavailable')
        with __import__('tempfile').NamedTemporaryFile(suffix='.mp4', delete=False) as tmp:
            tmp_path = tmp.name
        try:
            result = subprocess.run(
                ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi',
                 '-i', 'color=c=0x14503c:s=640x360:d=4', '-pix_fmt', 'yuv420p', tmp_path],
                capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0)
            with open(tmp_path, 'rb') as handle:
                frames = file_intake.video_frames(handle.read(), 'clip.mp4', max_frames=2)
            self.assertGreaterEqual(len(frames), 1)
            self.assertTrue(all(frame.startswith(b'\xff\xd8') for frame in frames))
        finally:
            import os
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)


class IntakeBriefTests(unittest.TestCase):
    def test_two_argument_article_callback_still_works(self):
        calls = []

        def legacy(source, transcript):
            calls.append((source, transcript))
            return {'title': 'قدیمی'}

        result = private_intake._call_make_article(
            legacy, 'منبع', '', {'kind': 'image'})
        self.assertEqual(result, {'title': 'قدیمی'})
        self.assertEqual(calls, [('منبع', '')])

    def test_three_argument_article_callback_receives_brief(self):
        received = {}

        def modern(source, transcript, brief=None):
            received['brief'] = brief
            return {'title': 'جدید'}

        brief = {'kind': 'image', 'has_brand_logo': False}
        result = private_intake._call_make_article(modern, 'منبع', '', brief)
        self.assertEqual(result, {'title': 'جدید'})
        self.assertIs(received['brief'], brief)

    def test_image_intake_skips_fresh_cover_when_logo_present(self):
        if not brand_logo.logo_available():
            self.skipTest('brand logo asset missing')
        image_bytes = _branded_jpeg_bytes()
        article = {
            'slug': 'logo-test', 'title': 'عنوان آموزشی تست',
            'description': 'شرح کوتاه آموزشی.', 'excerpt': 'خلاصه آموزشی.',
            'keywords': ['فارکس', 'ریسک'], 'body': ['بخش آموزشی'],
            'podcast_script': 'متن صوتی آموزشی.', 'reel_script': 'متن ریلز آموزشی.',
        }
        seen = {}
        binaries = []
        json_writes = []

        def make_article(source, transcript, brief=None):
            seen['brief'] = brief
            return article

        with patch.object(private_intake, 'generate_cover',
                          return_value=(b'fresh-cover', 'local-pillow')) as cover:
            processed = private_intake.process_private_upload(
                {'chat': {'id': 123}, 'photo': [{'file_id': 'file-1'}], 'caption': 'کپشن آموزشی'},
                {}, lambda file_id: image_bytes, lambda data, name: '', make_article,
                lambda path: '', lambda path, value, message: json_writes.append((path, value)),
                lambda *args, **kwargs: None, {},
                put_binary=lambda path, data, message: binaries.append((path, data)),
                analyze_image=lambda data, name: 'تحلیل بصری آموزشی تصویر')
            self.assertTrue(processed)
        self.assertTrue(seen['brief']['has_brand_logo'])
        cover.assert_not_called()
        draft = next(value for path, value in json_writes
                     if path.startswith('content-control/drafts/'))
        self.assertEqual(draft['visuals']['status'], 'user_image_with_brand_logo')
        self.assertIn('platform_files', draft['visuals'])


if __name__ == '__main__':
    unittest.main()
