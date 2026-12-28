import io
import os
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import cover_art
import cover_generator
import reel_renderer


class TopicDetectionTests(unittest.TestCase):
    def test_risk_topic_detected(self):
        scene, badge, _palette = cover_art.detect_topic('مدیریت ریسک در معامله فارکس')
        self.assertEqual(scene, 'risk')
        self.assertIn('ریسک', badge)

    def test_journal_topic_detected(self):
        scene, _badge, _palette = cover_art.detect_topic('چطور ژورنال معاملاتی بنویسیم؟')
        self.assertEqual(scene, 'journal')

    def test_session_topic_detected(self):
        scene, _badge, _palette = cover_art.detect_topic('ساعت شروع سشن لندن و نیویورک')
        self.assertEqual(scene, 'session')

    def test_unknown_topic_falls_back_to_chart(self):
        scene, _badge, _palette = cover_art.detect_topic('موضوع کاملاً نامرتبط xyz')
        self.assertEqual(scene, 'chart')

    def test_each_topic_has_distinct_palette(self):
        palettes = set()
        for scene, _badge, _kw, palette in cover_art.TOPICS:
            self.assertNotIn(palette, palettes, scene)
            palettes.add(palette)


class CoverRenderTests(unittest.TestCase):
    def test_horizontal_cover_size_and_jpeg(self):
        data = cover_art.render_illustrated_cover(
            'مدیریت ریسک در معامله فارکس', '', 'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        self.assertTrue(data.startswith(b'\xff\xd8'))
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))

    def test_vertical_reel_cover_size(self):
        data = cover_art.render_reel_cover_art(
            'مدیریت ریسک در معامله فارکس', 'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (720, 1280))

    def test_hook_parameter_reaches_cover(self):
        with_hook = cover_art.render_illustrated_cover(
            'تحلیل بازار فارکس امروز', '', 'یک قلاب کاملاً متفاوت برای تست')
        without_hook = cover_art.render_illustrated_cover(
            'تحلیل بازار فارکس امروز', '', '')
        self.assertNotEqual(with_hook, without_hook)

    def test_wrap_avoids_dangling_conjunction(self):
        img = Image.new('RGB', (1200, 630))
        draw = ImageDraw.Draw(img)
        font = cover_art._font(58, kufi=True)
        lines = cover_art._wrap(
            draw, 'آموزش نقدینگی و سویپ نقدینگی در بازار', font, 600, max_lines=3)
        for line in lines[:-1]:
            self.assertNotIn(
                line.split()[-1], ('و', 'یا', 'در', 'به', 'از', 'با', 'که', 'را'))

    def test_square_cover_size(self):
        data = cover_art.render_illustrated_cover(
            'مدیریت ریسک در معامله فارکس', 'حد ضرر را کجا بگذاریم؟',
            'قبل از ورود سناریو را بنویسید', width=1080, height=1080)
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1080, 1080))

    def test_subtitle_reaches_cover_with_hook(self):
        with_sub = cover_art.render_illustrated_cover(
            'تحلیل بازار فارکس امروز', 'یک زیرعنوان کاملاً متفاوت برای تست', 'یک قلاب متفاوت')
        without_sub = cover_art.render_illustrated_cover(
            'تحلیل بازار فارکس امروز', '', 'یک قلاب متفاوت')
        self.assertNotEqual(with_sub, without_sub)

    def test_clean_strips_box_glyphs(self):
        # Glyph-verified (fontTools cmap): both bundled fonts HAVE ؟ ، ؛ ٪
        # and ZWNJ, so ؟ must be KEPT (questions must stay questions);
        # only truly missing glyphs (… + () — –) are mapped/removed.
        cleaned = cover_art._clean('سناریو؟ (امروز) … آماده‌ای؟')
        for bad in ('…', '(', ')', '—', '–'):
            self.assertNotIn(bad, cleaned)
        self.assertIn('؟', cleaned)
        self.assertTrue(cleaned.endswith('؟'))
        # '+' is spaced out, never fused into the next word/number.
        self.assertEqual(cover_art._clean('سود +1.5R'), 'سود مثبت 1٫5')
        self.assertNotIn('و1', cover_art._clean('سود +1.5R'))
        self.assertNotIn('+', cover_art._clean('سود +1.5R'))
        self.assertNotIn('R', cover_art._clean('سود +1.5R'))
        # Kufi has no ':' glyph: it becomes the Persian separator.
        self.assertEqual(cover_art._clean('ورود: 100'), 'ورود؛ 100')
        # Sans keeps natural punctuation.
        self.assertEqual(cover_art._clean_sans('ورود: 100؟'), 'ورود: 100؟')

    def test_kufi_font_is_bundled(self):
        self.assertTrue(os.path.exists(cover_art.KUFIBOLD))
        font = cover_art._font(40, kufi=True)
        self.assertEqual(font.size, 40)

    def test_local_cover_delegates_to_art_engine(self):
        data = cover_generator.generate_cover_local(
            'مدیریت ریسک در معامله فارکس', '', 1200, 630,
            'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))

    def test_reel_renderer_uses_art_cover(self):
        data = reel_renderer.render_cover_image(
            'مدیریت ریسک در معامله فارکس', 'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        self.assertTrue(data.startswith(b'\xff\xd8'))
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (720, 1280))


class ExternalCoverTests(unittest.TestCase):
    def test_external_prompt_is_topic_aware(self):
        prompt = cover_generator.external_prompt(
            'مدیریت ریسک در معامله فارکس', '', 'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        self.assertIn('shield', prompt)
        self.assertIn('risk management', prompt)
        self.assertIn('no text', prompt)

    def test_external_prompt_includes_hook_mood(self):
        prompt = cover_generator.external_prompt(
            'مدیریت ریسک در معامله فارکس', '', 'حد ضرر را کجا بگذاریم؟')
        self.assertIn('حد ضرر', prompt)

    def test_overlay_text_renders_persian_on_background(self):
        bg = io.BytesIO()
        Image.new('RGB', (1536, 1024), (20, 60, 45)).save(bg, format='JPEG')
        data = cover_generator.overlay_cover_text(
            bg.getvalue(), 'مدیریت ریسک در معامله فارکس', '',
            'قبل از ورود فقط دو سؤال: ریسک و حد ابطال؟')
        self.assertTrue(data.startswith(b'\xff\xd8'))
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))

    def test_generate_cover_falls_back_to_local_without_key(self):
        # Classic disabled here so the test stays hermetic (no network);
        # cover_status tests cover the Classic reporting separately.
        with patch.dict('os.environ', {'POLLINATIONS_CLASSIC': '0'}, clear=True):
            data, provider = cover_generator.generate_cover(
                'تحلیل بازار فارکس امروز', '', 'قلاب تستی')
        self.assertEqual(provider, cover_generator.PROVIDER_LOCAL)
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 630))


if __name__ == '__main__':
    unittest.main()
