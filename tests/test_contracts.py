import re
import unittest
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = Path(os.environ.get('FOREXIN_SITE_PATH', '/tmp/github-audit/forexin-site'))


class BotContractTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding='utf-8')

    def assert_callbacks_have_code_paths(self, filename):
        source = self.read(filename)
        callbacks = set(re.findall(r"callback_data\s*=\s*['\"]([^'\"]+)", source))
        callbacks.update(re.findall(r"'callback_data'\s*:\s*['\"]([^'\"]+)", source))
        # URL buttons and dynamic draft actions are handled separately.
        ignored = {'view:', 'approve:', 'reject:', 'candidate-'}
        for callback in sorted(callbacks):
            if any(callback.startswith(prefix) for prefix in ignored):
                continue
            path_markers = [
                f"data == '{callback}'", f'data == "{callback}"',
                f"data.startswith('{callback}:'), f'data.startswith(\"{callback}:\")",
                f"text == '/{callback}'", f"'/ {callback}'".replace(' ', ''),
            ]
            grouped_values = re.findall(r"data\s+in\s*\(([^)]*)\)", source)
            has_grouped_path = any(re.search(r"['\"]" + re.escape(callback) + r"['\"]", value)
                                   for value in grouped_values)
            self.assertTrue(any(marker in source for marker in path_markers) or has_grouped_path,
                            f'{filename}: callback has no visible handler path: {callback}')

    def test_content_commands_and_callbacks(self):
        source = self.read('content_agent.py')
        for command in ('/start', '/status', '/control', '/drafts'):
            self.assertIn(command, source)
        self.assert_callbacks_have_code_paths('content_agent.py')

    def test_main_bots_keep_critical_callbacks(self):
        for filename in ('bot.py', 'bot2.py'):
            source = self.read(filename)
            for callback in ('gold', 'usdt', 'sessions', 'guide', 'guide_audio', 'assistant'):
                self.assertIn(f"callback_data='{callback}'", source, filename)

    def test_callback_feedback_precedes_membership_api(self):
        for filename in ('bot.py', 'bot2.py'):
            source = self.read(filename)
            handler = source[source.index('def cb(c):'):]
            feedback = handler.index('درخواست دریافت شد')
            membership = handler.index('is_free_member(uid)')
            self.assertLess(feedback, membership, filename)

    def test_session_and_daily_message_publisher(self):
        import session_publisher
        import json
        from datetime import datetime

        daily = json.loads((ROOT / 'content' / 'daily_messages.json').read_text(encoding='utf-8'))
        self.assertTrue(daily['affirmations'])
        self.assertTrue(daily['wisdom'])
        sent = []
        original_send = session_publisher.send_message
        original_save = session_publisher.save_state
        try:
            session_publisher.send_message = lambda text: sent.append(text)
            session_publisher.save_state = lambda state: None
            now = datetime(2026, 12, 7, 9, 5, tzinfo=session_publisher.TEHRAN)
            state = {}
            self.assertTrue(session_publisher.publish_daily_message(now, state))
            self.assertFalse(session_publisher.publish_daily_message(now, state))
            self.assertEqual(len(sent), 1)
            self.assertIn('جمله تأکیدی', sent[0])
            self.assertIn('حکمت آموزشی', sent[0])
            event_keys = [row[0] for row in session_publisher.EVENTS]
            self.assertIn('newyork_stocks_open', event_keys)
            stock_events = list(session_publisher.event_instances(
                datetime(2026, 12, 7, 15, 0, tzinfo=session_publisher.TEHRAN)))
            stock = next(item for item in stock_events if item[0] == 'newyork_stocks_open')
            self.assertEqual(stock[2].strftime('%H:%M'), '18:00')
        finally:
            session_publisher.send_message = original_send
            session_publisher.save_state = original_save

    def test_assistant_ignores_unapproved_knowledge(self):
        import assistant_engine

        original_questions = assistant_engine._questions
        original_faq = assistant_engine._active_faq
        original_cache = assistant_engine._KNOWLEDGE_CACHE.copy()
        try:
            assistant_engine._questions = lambda: []
            assistant_engine._active_faq = lambda: []
            assistant_engine._KNOWLEDGE_CACHE = {
                'at': 10**12,
                'rows': [
                    {'id': 'draft', 'title': 'موضوع پیش‌نویس', 'status': 'draft',
                     'safe_for_assistant': True, 'text': 'پاسخ پیش‌نویس محرمانه',
                     'keywords': ['پیش‌نویس']},
                    {'id': 'approved', 'title': 'مدیریت ریسک تأییدشده', 'status': 'approved',
                     'safe_for_assistant': True, 'text': 'ریسک را پیش از معامله مشخص کنید.',
                     'keywords': ['ریسک']},
                ],
            }
            result = assistant_engine.answer_question('مدیریت ریسک')
            self.assertTrue(result['matched'])
            self.assertEqual(result['id'], 'approved')
            self.assertNotIn('پیش‌نویس محرمانه', result.get('answer', ''))
        finally:
            assistant_engine._questions = original_questions
            assistant_engine._active_faq = original_faq
            assistant_engine._KNOWLEDGE_CACHE = original_cache


class SiteContractTests(unittest.TestCase):
    def test_site_files_and_navigation(self):
        self.assertTrue(SITE.exists(), 'site checkout is required in the audit workspace')
        nav = (SITE / 'nav.js').read_text(encoding='utf-8')
        self.assertEqual(nav.count('var root='), 1)
        self.assertEqual(nav.count("['chart.html'"), 1)
        for name in ('index.html', 'chart.html', 'learn.html', 'assistant.html', 'podcasts.html'):
            source = (SITE / name).read_text(encoding='utf-8')
            self.assertIn('<div id="nav"></div>', source, name)
            self.assertIn('nav.js', source, name)
        chart = (SITE / 'chart.html').read_text(encoding='utf-8')
        self.assertIn('OANDA%3AXAUUSD', chart)
        self.assertNotIn('TradingView.widget', chart)
        self.assertNotIn('s3.tradingview.com/tv.js', chart)

    def test_local_html_references_exist(self):
        from html.parser import HTMLParser

        class Parser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.refs = []
            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag in ('a', 'link') and values.get('href'):
                    self.refs.append(values['href'])
                if tag in ('script', 'iframe') and values.get('src'):
                    self.refs.append(values['src'])

        missing = []
        for page in SITE.rglob('*.html'):
            parser = Parser()
            parser.feed(page.read_text(encoding='utf-8', errors='ignore'))
            for ref in parser.refs:
                if ref.startswith(('#', 'http://', 'https://', 'mailto:', 'tel:', 'javascript:')):
                    continue
                target = (page.parent / ref.split('#')[0].split('?')[0]).resolve()
                if not target.exists():
                    missing.append(f'{page}:{ref}')
        self.assertEqual(missing, [], '\n'.join(missing))


if __name__ == '__main__':
    unittest.main()
