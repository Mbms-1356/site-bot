"""Tests for whole-channel archive reread (channel_archive) and its buttons.

Presentation/logic only: no Telegram or GitHub calls. Invariants:
- only the passed approved records are read (pure functions, no I/O);
- gaps (missing/thin topics) are detected and filled with ideas first;
- ideas always carry the educational risk note and never claim profit;
- the new buttons exist, fit Telegram's 64-byte callback limit, and are
  described in the button guide;
- competitor mapping never copies competitor text.
"""
import unittest

import channel_archive
import content_agent
import content_panel


def sample_records():
    archive = [
        {'id': 'risk-1', 'title': 'مدیریت ریسک و حد ضرر', 'status': 'approved',
         'keywords': ['ریسک', 'حد ضرر'], 'category': 'آموزش'},
        {'id': 'risk-2', 'title': 'حجم معامله بر اساس سرمایه', 'status': 'published',
         'keywords': ['ریسک', 'سرمایه'], 'category': 'آموزش'},
        {'id': 'risk-3', 'title': 'ابطال سناریو و خروج', 'status': 'approved',
         'keywords': ['ریسک', 'ابطال'], 'category': 'آموزش'},
        {'id': 'journal-1', 'title': 'ژورنال معاملاتی روزانه', 'status': 'approved',
         'keywords': ['ژورنال'], 'category': 'ابزار'},
    ]
    knowledge = [
        {'id': 'risk-1', 'title': 'مدیریت ریسک و حد ضرر', 'keywords': ['ریسک'],
         'safe_for_assistant': True},
        {'id': 'lit-1', 'title': 'نقدینگی و سویپ در LIT', 'keywords': ['نقدینگی', 'سویپ'],
         'safe_for_assistant': True},
    ]
    return archive, knowledge


class ChannelArchiveTests(unittest.TestCase):
    def test_summary_dedupes_by_id_and_finds_gaps(self):
        archive, knowledge = sample_records()
        summary = channel_archive.summarize_archive(archive, knowledge)
        # risk-1 appears in both indexes but counts once: 4 archive + 1 new = 5
        self.assertEqual(summary['total_lessons'], 5)
        gap_topics = {g['topic'] for g in summary['gaps']}
        self.assertIn('psychology', gap_topics)   # missing entirely
        self.assertIn('journal', gap_topics)      # only 1 lesson -> thin
        self.assertNotIn('risk', gap_topics)      # 3 lessons -> ok
        self.assertIn('ریسک', summary['top_keywords'])

    def test_cluster_of_persian_topics(self):
        self.assertEqual(channel_archive.cluster_of({'title': 'روانشناسی معامله‌گر و ترس'}), 'psychology')
        self.assertEqual(channel_archive.cluster_of({'title': 'سشن لندن و کلوز نیویورک'}), 'session')
        self.assertEqual(channel_archive.cluster_of({'title': 'نقدینگی و سویپ'}), 'lit')

    def test_ideas_fill_gaps_first_and_carry_risk_note(self):
        archive, knowledge = sample_records()
        result = channel_archive.build_ideas(archive, knowledge, max_ideas=12)
        self.assertTrue(result['ideas'])
        self.assertEqual(result['ideas'][0]['kind'], 'gap-fill')
        for idea in result['ideas']:
            self.assertIn('بدون سیگنال و تضمین سود', idea['risk_note'])
            self.assertEqual(idea['risk_note'], channel_archive.RISK_NOTE)
            self.assertIn('cover_brief', idea)
            self.assertEqual(idea['cover_brief']['sizes']['website_cover'], [1200, 630])
        self.assertLessEqual(len(result['ideas']), 12)

    def test_empty_archive_still_produces_gap_ideas(self):
        result = channel_archive.build_ideas([], [])
        self.assertEqual(result['summary']['total_lessons'], 0)
        self.assertTrue(result['ideas'])
        self.assertTrue(all(i['kind'] == 'gap-fill' for i in result['ideas']))

    def test_competitor_gap_never_copies_text(self):
        archive, _knowledge = sample_records()
        items = [
            {'title': 'روانشناسی ترید برای مبتدی‌ها', 'platform': 'instagram'},
            {'title': 'مدیریت ریسک حرفه‌ای', 'platform': 'youtube'},
        ]
        out = channel_archive.competitor_gap_ideas(archive, items)
        topics = {s['our_gap_topic'] for s in out['suggestions']}
        self.assertIn('psychology', topics)
        self.assertNotIn('risk', topics)  # risk is already covered (3 lessons)
        for s in out['suggestions']:
            self.assertNotIn('کپی از رقیب', s['suggested_angle'].replace('بدون کپی از رقیب', ''))


class ChannelArchiveButtonTests(unittest.TestCase):
    def test_new_buttons_exist_and_fit_limit(self):
        callbacks = {b['callback_data'] for row in content_panel.OPERATIONS_MENU['inline_keyboard'] for b in row}
        self.assertIn('channel-reread', callbacks)
        self.assertIn('archive-ideas', callbacks)
        for row in content_panel.OPERATIONS_MENU['inline_keyboard']:
            for button in row:
                self.assertLessEqual(len(button['callback_data'].encode('utf-8')), 64)

    def test_guide_describes_new_buttons(self):
        self.assertIn('بازخوانی آرشیو کانال', content_panel.BUTTON_GUIDE)
        self.assertIn('ایده از آرشیو', content_panel.BUTTON_GUIDE)

    def test_agent_reexports_and_wires_handlers(self):
        self.assertTrue(callable(content_agent.build_archive_ideas))
        self.assertTrue(callable(content_agent.summarize_archive))
        self.assertTrue(callable(content_agent.competitor_gap_ideas))


if __name__ == '__main__':
    unittest.main()
