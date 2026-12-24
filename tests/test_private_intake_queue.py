import json
import unittest

from private_intake_queue import (
    QUEUE_PATH,
    claim_next,
    complete,
    enqueue,
    fail,
    quarantine,
    recover_interrupted,
    seconds_until_next_retry,
)


class PrivateIntakeQueueTests(unittest.TestCase):
    def setUp(self):
        self.store = {QUEUE_PATH: '[]'}

    def fetch(self, path):
        return self.store.get(path, '')

    def put(self, path, value, message):
        self.store[path] = json.dumps(value, ensure_ascii=False)

    def items(self):
        return json.loads(self.store[QUEUE_PATH])

    def test_duplicate_telegram_update_is_enqueued_once(self):
        update = {'update_id': 71, 'message': {'text': 'محتوای خصوصی'}}
        self.assertTrue(enqueue(update, 'private_message', self.fetch, self.put, now=10))
        self.assertFalse(enqueue(update, 'private_message', self.fetch, self.put, now=11))
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.items()[0]['update'], update)

    def test_updates_are_processed_in_telegram_id_order(self):
        enqueue({'update_id': 82, 'channel_post': {'text': 'second'}},
                'channel_post', self.fetch, self.put, now=10)
        enqueue({'update_id': 81, 'channel_post': {'text': 'first'}},
                'channel_post', self.fetch, self.put, now=11)
        self.assertEqual([item['update_id'] for item in self.items()], ['81', '82'])

    def test_oversized_private_update_is_rejected_without_saving(self):
        with self.assertRaisesRegex(RuntimeError, 'queue is full'):
            enqueue({'update_id': 83, 'message': {'text': 'x' * 800_000}},
                    'private_message', self.fetch, self.put, now=10)
        self.assertEqual(self.store[QUEUE_PATH], '[]')

    def test_claim_is_persisted_before_processing_and_completion_drops_raw_update(self):
        enqueue({'update_id': 72, 'channel_post': {'text': 'private'}},
                'channel_post', self.fetch, self.put, now=10)
        job = claim_next(self.fetch, self.put, now=20)
        self.assertEqual(job['status'], 'processing')
        self.assertEqual(self.items()[0]['status'], 'processing')
        self.assertEqual(self.items()[0]['attempts'], 1)
        self.assertTrue(complete(72, 'draft-created', self.fetch, self.put, now=30))
        finished = self.items()[0]
        self.assertEqual(finished['status'], 'completed')
        self.assertNotIn('update', finished)
        self.assertEqual(finished['result'], 'draft-created')

    def test_failures_retry_with_backoff_then_stop(self):
        enqueue({'update_id': 73, 'message': {'text': 'private'}},
                'private_message', self.fetch, self.put, now=10)
        job = claim_next(self.fetch, self.put, now=10)
        first = fail(73, 'TimeoutError', self.fetch, self.put, now=10)
        self.assertEqual(first['status'], 'retry_pending')
        self.assertEqual(seconds_until_next_retry(self.fetch, now=10), 5)
        self.assertIsNone(claim_next(self.fetch, self.put, now=14))
        job = claim_next(self.fetch, self.put, now=15)
        self.assertEqual(job['attempts'], 2)
        fail(73, 'TimeoutError', self.fetch, self.put, now=15)
        job = claim_next(self.fetch, self.put, now=25)
        self.assertEqual(job['attempts'], 3)
        failed = fail(73, 'TimeoutError', self.fetch, self.put, now=25)
        self.assertEqual(failed['status'], 'failed')
        self.assertIsNone(seconds_until_next_retry(self.fetch, now=25))

    def test_newer_update_waits_for_oldest_retry_to_be_due_and_completed(self):
        enqueue({'update_id': 75, 'message': {'text': 'older'}},
                'private_message', self.fetch, self.put, now=10)
        enqueue({'update_id': 76, 'message': {'text': 'newer'}},
                'private_message', self.fetch, self.put, now=10)
        first = claim_next(self.fetch, self.put, now=10)
        self.assertEqual(first['update_id'], '75')
        fail(75, 'TimeoutError', self.fetch, self.put, now=10)

        self.assertIsNone(claim_next(self.fetch, self.put, now=14))
        self.assertEqual(seconds_until_next_retry(self.fetch, now=14), 1)
        retried = claim_next(self.fetch, self.put, now=15)
        self.assertEqual(retried['update_id'], '75')
        complete(75, 'draft-created', self.fetch, self.put, now=16)
        following = claim_next(self.fetch, self.put, now=16)
        self.assertEqual(following['update_id'], '76')

    def test_interrupted_processing_is_quarantined_not_replayed(self):
        enqueue({'update_id': 74, 'message': {'text': 'private'}},
                'private_message', self.fetch, self.put, now=10)
        claim_next(self.fetch, self.put, now=10)
        recovered = recover_interrupted(self.fetch, self.put, now=20)
        self.assertEqual([item['update_id'] for item in recovered], ['74'])
        self.assertEqual(recover_interrupted(self.fetch, self.put, now=21), [])
        self.assertEqual(self.items()[0]['status'], 'needs_review')
        self.assertIsNone(claim_next(self.fetch, self.put, now=30))

    def test_unknown_external_side_effect_is_quarantined_without_retry(self):
        enqueue({'update_id': 78, 'message': {'text': 'private'}},
                'private_message', self.fetch, self.put, now=10)
        claim_next(self.fetch, self.put, now=10)
        item = quarantine(78, 'TelegramUploadOutcomeUnknownError',
                          self.fetch, self.put, now=20)
        self.assertEqual(item['status'], 'needs_review')
        self.assertEqual(self.items()[0]['status'], 'needs_review')
        self.assertIn('TelegramUploadOutcomeUnknownError', self.items()[0]['last_error'])
        self.assertIsNone(claim_next(self.fetch, self.put, now=30))

    def test_late_worker_cannot_overwrite_shutdown_quarantine(self):
        enqueue({'update_id': 77, 'message': {'text': 'private'}},
                'private_message', self.fetch, self.put, now=10)
        claim_next(self.fetch, self.put, now=10)
        recover_interrupted(self.fetch, self.put, now=20)

        self.assertFalse(complete(77, 'draft-created', self.fetch, self.put, now=21))
        self.assertIsNone(fail(77, 'TimeoutError', self.fetch, self.put, now=21))
        self.assertEqual(self.items()[0]['status'], 'needs_review')


if __name__ == '__main__':
    unittest.main()
