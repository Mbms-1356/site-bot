import json
import re
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / 'content' / 'challenges.json'
ARCHIVE = ROOT / 'content' / 'challenges_archive' / '2026-12.json'
REQUIRED = {'id', 'category', 'difficulty', 'question', 'options', 'correct', 'explanation', 'tip'}
CATEGORIES = {
    'مدیریت ریسک', 'روان\u200cشناسی', 'سشن\u200cها', 'تحلیل', 'LIT و آموزش', 'اشتباهات رایج'
}


class ChallengeBankTests(unittest.TestCase):
    def load(self, path):
        with path.open(encoding='utf-8') as handle:
            return json.load(handle)

    def test_current_bank_is_monthly_24_question_contract(self):
        rows = self.load(BANK)
        self.assertGreaterEqual(len(rows), 24)
        self.assertEqual(len(rows), len({row['id'] for row in rows}))
        self.assertEqual(len(rows), len({row['question'] for row in rows}))
        self.assertEqual(Counter(row['category'] for row in rows), Counter({name: 4 for name in CATEGORIES}))
        for row in rows:
            self.assertTrue(REQUIRED <= row.keys(), row.get('id'))
            self.assertEqual(len(row['options']), 3, row['id'])
            self.assertIn(row['correct'], (0, 1, 2), row['id'])
            self.assertTrue(all(isinstance(option, str) and option.strip() for option in row['options']))
            self.assertTrue(all(isinstance(row[field], str) and row[field].strip() for field in ('question', 'explanation', 'tip')))
            self.assertNotRegex(row['question'], r'(?i)\b(?:buy|sell|signal|guarantee|سود قطعی|سیگنال قطعی)\b')

    def test_archive_is_previous_bank_and_does_not_duplicate_current_ids(self):
        old = self.load(ARCHIVE)
        current = self.load(BANK)
        self.assertTrue(old)
        self.assertTrue(all(row['id'] not in {item['id'] for item in current} for row in old))
        self.assertNotEqual(old, current)

    def test_questions_are_not_duplicate_after_basic_normalization(self):
        rows = self.load(BANK)
        normalized = [re.sub(r'[^\w\u0600-\u06ff]+', '', row['question'].lower()) for row in rows]
        self.assertEqual(len(normalized), len(set(normalized)))


if __name__ == '__main__':
    unittest.main()
