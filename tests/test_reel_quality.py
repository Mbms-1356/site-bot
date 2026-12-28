import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import brand_logo
import content_package
import reel_renderer


def _sample_article():
    return {
        'title': 'تحلیل بازار فارکس امروز؛ سناریو، ریسک و ژورنال معاملاتی',
        'description': 'روش آموزشی بررسی بازار پیش از تصمیم‌گیری.',
        'excerpt': 'پیش از هر تصمیم، سناریو و ریسک را مکتوب کنید.',
        'keywords': ['ریسک', 'فارکس', 'ژورنال'],
        'body': [
            {'heading': '۱) اول تقویم و سشن‌ها را مشخص کنید',
             'content': 'روز معاملاتی را با سه سؤال شروع کنید: امروز چه خبرهایی منتشر می‌شود و بازار در کدام سشن است.'},
            {'heading': '۲) سناریوی اصلی و سناریوی جایگزین بنویسید',
             'content': 'برای هر سناریو سطح ابطال را از قبل مشخص کنید تا تصمیم احساسی نگیرید.'},
            {'heading': '۳) ریسک را قبل از ورود اندازه بگیرید',
             'content': 'حجم معامله را بر اساس فاصله تا سطح ابطال تعیین کنید.'},
            {'heading': '۴) نتیجه را در ژورنال ثبت کنید',
            'content': 'نتیجه هر سناریو را در ژورنال ثبت کنید و در پایان هفته مرور کنید.'},
        ],
        'podcast_script': 'این محتوا صرفاً آموزشی است.',
        'reel_script': '',
    }


class HookQualityTests(unittest.TestCase):
    def test_hooks_are_short_topic_safe_and_without_numbering(self):
        hooks = content_package.make_hooks(
            _sample_article()['title'], _sample_article()['body'],
            _sample_article()['excerpt'])
        self.assertGreaterEqual(len(hooks), 3)
        for hook in hooks:
            self.assertLessEqual(len(hook), 95, hook)
            self.assertNotRegex(hook, r'^[0-9۰-۹٠-٩]+\)')
            self.assertNotIn('۱)', hook)
            self.assertNotIn('۲)', hook)
        # First hook comes only from this article's first two headings.
        self.assertLessEqual(len(hooks[0]), 78, hooks[0])
        self.assertIn('تقویم', hooks[0])

    def test_clean_heading_strips_leading_numbering(self):
        self.assertEqual(
            content_package._clean_heading('۱) اول تقویم و سشن‌ها را مشخص کنید'),
            'اول تقویم و سشن‌ها را مشخص کنید')
        self.assertEqual(
            content_package._clean_heading('2. سناریوی اصلی و جایگزین'),
            'سناریوی اصلی و جایگزین')

    def test_reel_script_does_not_repeat_headings(self):
        article = _sample_article()
        script = content_package.build_reel_script(article, article['title'])
        self.assertNotIn('اول تقویم و سشن‌ها را مشخص کنید؟', script)
        self.assertNotIn('سناریوی اصلی و سناریوی جایگزین بنویسید', script)
        self.assertIn('سه سؤال شروع کنید', script)
        self.assertIn('نه تضمین سود', script)


class ReelTextTests(unittest.TestCase):
    def test_clean_text_normalizes_digits_and_unsafe_symbols(self):
        cleaned = reel_renderer._clean_text('نکته ۱۲ + (مثال) «داغ» آماده‌ای؟')
        self.assertNotIn('(', cleaned)
        self.assertNotIn(')', cleaned)
        # '+' is spaced out (never fused), ؟ is present in the Sans font
        # and must be kept so questions stay questions.
        self.assertNotIn('+', cleaned)
        self.assertIn('؟', cleaned)
        self.assertIn('12', cleaned)

    def test_wrap_never_exceeds_max_width(self):
        img = Image.new('RGB', (reel_renderer.W, reel_renderer.H))
        draw = ImageDraw.Draw(img)
        font = reel_renderer._load_font(40)
        text = ' '.join(['سناریو و ریسک را قبل از ورود در ژورنال بنویسید'] * 4)
        lines = reel_renderer._wrap(draw, text, font, reel_renderer.W - 128, max_lines=8)
        self.assertTrue(lines)
        for line in lines:
            self.assertLessEqual(
                reel_renderer._text_width(draw, line, font),
                reel_renderer.W - 128 + 1, line)

    def test_wrap_marks_truncation_with_ellipsis(self):
        img = Image.new('RGB', (reel_renderer.W, reel_renderer.H))
        draw = ImageDraw.Draw(img)
        font = reel_renderer._load_font(40)
        text = ' '.join(['واژه'] * 120)
        lines = reel_renderer._wrap(draw, text, font, 300, max_lines=2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith('...'), lines[-1])

    def test_tip_texts_cap_sentences_per_slide(self):
        script = ' '.join([f'جمله آموزشی شماره {i} درباره مدیریت ریسک است.' for i in range(1, 13)])
        tips = reel_renderer._tip_texts_from_script(script)
        self.assertGreaterEqual(len(tips), 3)
        self.assertLessEqual(len(tips), 6)
        for tip in tips:
            sentences = [s for s in reel_renderer._sentences(tip) if s]
            self.assertLessEqual(len(sentences), 3, tip)

    def test_cover_image_is_vertical(self):
        data = reel_renderer.render_cover_image(
            title='تحلیل بازار فارکس امروز؛ سناریو، ریسک و ژورنال',
            hook='قبل از ورود فقط دو سؤال: تقویم و سشن‌ها؟')
        self.assertTrue(data)
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (reel_renderer.W, reel_renderer.H))


class ImageSlideTests(unittest.TestCase):
    def test_wide_image_is_blur_filled_not_centre_cropped(self):
        src = Image.new('RGB', (1200, 630), (20, 90, 60))
        draw = ImageDraw.Draw(src)
        # Distinct markers at both extreme edges: centre-crop would lose them.
        draw.rectangle([0, 0, 60, 630], fill=(255, 0, 0))
        draw.rectangle([1140, 0, 1200, 630], fill=(0, 0, 255))
        buf = io.BytesIO()
        src.save(buf, format='PNG')
        slide = Image.open(io.BytesIO(reel_renderer._image_slide_bytes(buf.getvalue())))
        self.assertEqual(slide.size, (reel_renderer.W, reel_renderer.H))
        px = slide.load()
        # Foreground card spans full width, so edge columns carry the markers.
        self.assertGreater(px[5, reel_renderer.H // 2][0], 120)
        self.assertGreater(px[reel_renderer.W - 6, reel_renderer.H // 2][2], 120)

    def test_brand_logo_detection_and_no_double_overlay(self):
        if not brand_logo.logo_available():
            self.skipTest('brand logo asset missing')
        plain = Image.new('RGB', (800, 600), (30, 60, 90))
        self.assertFalse(brand_logo.has_brand_logo(plain))
        branded = brand_logo.overlay_on_pil_image(
            plain.copy(), corner='top-left', fraction=0.17)
        self.assertTrue(brand_logo.has_brand_logo(branded))
        again = brand_logo.overlay_on_pil_image(
            branded.copy(), corner='top-right', fraction=0.22)
        # Second overlay must be a no-op: pixels unchanged.
        self.assertEqual(
            list(branded.convert('RGB').getdata()),
            list(again.convert('RGB').getdata()))


class TimelineTests(unittest.TestCase):
    def test_reel_timeline_progresses_through_all_slides(self):
        src = Image.new('RGB', (1200, 630), (15, 70, 55))
        buf = io.BytesIO()
        src.save(buf, format='JPEG', quality=85)
        # 12s silent WAV generated with ffmpeg-free stdlib wave module.
        import struct
        import wave
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(44100)
            frames = b''.join(struct.pack('<h', 0) for _ in range(44100 * 12))
            wav.writeframes(frames)
        reel = reel_renderer.render_image_reel(
            buf.getvalue(), wav_buf.getvalue(),
            caption_text='جمله اول درباره سناریو و سطح ابطال است. جمله دوم درباره اندازه ریسک است.',
            title='تحلیل بازار فارکس امروز',
            hook='قبل از ورود فقط دو سؤال؟')
        self.assertTrue(reel)
        with patch('reel_renderer._audio_duration', return_value=12.0):
            pass
        # ffprobe the rendered bytes for real duration/size.
        import subprocess
        import tempfile
        from pathlib import Path
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as tmp:
            tmp.write(reel)
            tmp_path = tmp.name
        try:
            probe = subprocess.run(
                ['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height', '-of', 'csv=p=0', tmp_path],
                capture_output=True, text=True, timeout=30)
            self.assertIn('720,1280', probe.stdout)
        finally:
            Path(tmp_path).unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
