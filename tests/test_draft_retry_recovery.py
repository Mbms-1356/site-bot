"""Focused tests for draft status visibility and Telegram delivery safety.

Run from the repository root with:
    python3 -m unittest discover -s tests -p 'test_draft_retry_recovery.py' -v

"""
import copy
import json
import unittest
from unittest.mock import patch

import content_agent
import content_control


class DraftRetryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self._manual_patch = patch.object(content_agent, 'MANUAL_DELIVERY_ONLY', False)
        self._manual_patch.start()

    def tearDown(self):
        self._manual_patch.stop()

    def approved_package(self, text='متن آموزشی درباره مدیریت ریسک.'):
        checks = {key: True for key in content_control.REQUIRED_APPROVAL_CHECKS}
        return {
            'id': 'draft-retry-test',
            'slug': 'draft-retry-test',
            'status': 'approved',
            'quality': {
                'score': 100,
                'blocked': False,
                'needs_review': False,
                'audit': {'passed': True, 'blocked': False, 'checks': checks},
            },
            'platforms': {'telegram': {'text': text}},
            'publishing': {'telegram_text_chunks_sent': []},
        }

    def test_drafts_button_shows_private_status_and_identifiers(self):
        index = [
            {'id': 'waiting-1', 'title': 'پیش‌نویس منتظر بررسی',
             'status': 'waiting_for_approval', 'score': 92},
            {'id': 'rejected-2', 'title': 'پیش‌نویس ردشده',
             'status': 'rejected', 'score': 65},
        ]
        sent_messages = []
        updates = [{
            'update_id': 501,
            'callback_query': {
                'id': 'callback-drafts-501',
                'from': {'id': 123},
                'message': {'chat': {'id': 123, 'type': 'private'}},
                'data': 'drafts',
            },
        }]
        with patch.object(content_agent, 'state_load', return_value={'offset': 0, 'seen': []}), \
             patch.object(content_agent, 'state_save'), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent, 'gh_text', return_value=json.dumps(index)) as gh_text, \
             patch.object(content_agent, 'tg', return_value={'ok': True}) as tg, \
             patch.object(content_agent, 'tg_send', side_effect=lambda chat_id, text, *args: sent_messages.append(text)):
            content_agent.process_once(updates)

        output = '\n'.join(sent_messages)
        self.assertIn('waiting_for_approval', output)
        self.assertIn('rejected', output)
        self.assertIn('waiting-1', output)
        self.assertIn('rejected-2', output)
        self.assertIn('🔒 پیش‌نویس خصوصی', output)
        gh_text.assert_called_once_with(content_control.INDEX_PATH, content_agent.SITE_REPO)
        self.assertEqual(tg.call_args.args[0], 'answerCallbackQuery')

    def test_private_update_is_durably_queued_before_offset_commit_and_worker_start(self):
        events = []
        update = {'update_id': 900, 'message': {'chat': {'id': 123, 'type': 'private'},
                                                'text': 'محتوای ورودی'}}

        def enqueue(saved_update, kind, fetch, put):
            events.append(('queue', saved_update['update_id'], kind))
            return True

        with patch.object(content_agent, 'state_load', return_value={'offset': 0}), \
             patch.object(content_agent, 'state_save', side_effect=lambda st: events.append(('offset', st['offset']))), \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent.private_intake_queue, 'enqueue', side_effect=enqueue), \
             patch.object(content_agent, 'tg_send', side_effect=lambda *args, **kwargs: events.append(('ack',))), \
             patch.object(content_agent, 'start_private_queue_worker', side_effect=lambda: events.append(('worker',))):
            content_agent.process_once([update])

        labels = [event[0] for event in events]
        self.assertLess(labels.index('queue'), labels.index('offset'))
        self.assertLess(labels.index('offset'), labels.index('worker'))
        self.assertEqual(next(event[1] for event in events if event[0] == 'offset'), 900)

    def test_queue_persistence_failure_does_not_ack_or_commit_offset(self):
        update = {'update_id': 901, 'message': {'chat': {'id': 123, 'type': 'private'},
                                                'text': 'محتوای ورودی'}}
        with patch.object(content_agent, 'state_load', return_value={'offset': 0}), \
             patch.object(content_agent, 'state_save') as save_state, \
             patch.object(content_agent, 'is_content_admin', return_value=True), \
             patch.object(content_agent.private_intake_queue, 'enqueue', side_effect=RuntimeError('storage failed')), \
             patch.object(content_agent, 'tg_send') as send_message, \
             patch.object(content_agent, 'start_private_queue_worker') as start_worker:
            with self.assertRaisesRegex(RuntimeError, 'storage failed'):
                content_agent.process_once([update])
        save_state.assert_not_called()
        send_message.assert_not_called()
        start_worker.assert_not_called()

    def test_only_read_only_telegram_methods_are_retried(self):
        ok_response = json.dumps({'ok': True, 'result': []}).encode()
        with patch.object(content_agent, 'http', side_effect=[TimeoutError(), ok_response]) as request, \
             patch.object(content_agent.time, 'sleep'):
            self.assertEqual(content_agent.tg('getUpdates')['result'], [])
            self.assertEqual(request.call_count, 2)

        with patch.object(content_agent, 'http', side_effect=TimeoutError()) as request:
            with self.assertRaises(TimeoutError):
                content_agent.tg('sendMessage', {'chat_id': 123, 'text': 'public'})
            request.assert_called_once()

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_explicit_send_rejection_is_not_automatically_retried(self):
        package = self.approved_package()
        attempts = []
        delivered = []

        def telegram(method, params=None):
            if method != 'sendMessage':
                return {'ok': True}
            text = params['text']
            attempts.append(text)
            if len(attempts) == 1:
                return {'ok': False, 'description': 'temporary rejection'}
            delivered.append(text)
            return {'ok': True, 'result': {'message_id': 700}}

        with patch.object(content_agent, 'tg', side_effect=telegram):
            with self.assertRaisesRegex(RuntimeError, 'rejected'):
                content_agent.publish_channel_package(package, lambda value: None)
            with self.assertRaisesRegex(RuntimeError, 'rejected'):
                content_agent.publish_channel_package(package, lambda value: None)

        self.assertEqual(len(attempts), 1)
        self.assertEqual(delivered, [])
        self.assertEqual(package['publishing']['telegram_delivery_ledger']['text:0']['status'], 'rejected')

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_confirmed_chunk_is_skipped_and_ambiguous_next_chunk_is_blocked(self):
        package = self.approved_package('م' * 1800)
        attempts = []
        delivered = []
        checkpoints = []

        def telegram(method, params=None):
            if method != 'sendMessage':
                return {'ok': True}
            text = params['text']
            attempts.append(text)
            if len(attempts) == 2:
                delivered.append(text)
                raise TimeoutError('response lost after remote acceptance')
            delivered.append(text)
            return {'ok': True, 'result': {'message_id': 701 + len(delivered)}}

        def save_checkpoint(value):
            checkpoints.append(copy.deepcopy(value))

        with patch.object(content_agent, 'tg', side_effect=telegram):
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                content_agent.publish_channel_package(package, save_checkpoint)
            self.assertTrue(checkpoints, 'the first accepted chunk should be checkpointed')
            resumed = copy.deepcopy(checkpoints[-1])
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                content_agent.publish_channel_package(resumed, save_checkpoint)

        self.assertEqual(len(delivered), 2)
        self.assertEqual(delivered[0], attempts[0])
        self.assertEqual(delivered[1], attempts[1])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(resumed['publishing']['telegram_text_chunks_sent'], [0])
        self.assertEqual(resumed['publishing']['telegram_delivery_ledger']['text:1']['status'], 'unknown')

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_lost_http_response_after_remote_acceptance_should_not_send_twice(self):
        package = self.approved_package()
        remotely_accepted = []

        def unreliable_http(url, data=None, headers=None, timeout=60, method=None):
            if '/sendMessage' in url:
                remotely_accepted.append(url)
                if len(remotely_accepted) == 1:
                    # Telegram accepted the message, but the HTTP response was lost.
                    raise TimeoutError('response lost after remote acceptance')
                return json.dumps({'ok': True, 'result': {'message_id': 702}}).encode()
            return json.dumps({'ok': True}).encode()

        with patch.object(content_agent, 'http', side_effect=unreliable_http):
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                content_agent.publish_channel_package(package, lambda value: None)
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                content_agent.publish_channel_package(package, lambda value: None)

        self.assertEqual(len(remotely_accepted), 1,
                         'ambiguous delivery must not be blindly retried')
        self.assertEqual(package['publishing']['telegram_delivery_ledger']['text:0']['status'], 'unknown')

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_failed_checkpoint_after_acceptance_should_not_duplicate_on_recovery(self):
        package = self.approved_package()
        durable_snapshot = None
        remotely_accepted = []
        save_calls = 0

        def telegram(method, params=None):
            if method == 'sendMessage':
                remotely_accepted.append(params['text'])
                return {'ok': True, 'result': {'message_id': 703}}
            return {'ok': True}

        def persist(value):
            nonlocal save_calls, durable_snapshot
            save_calls += 1
            if save_calls == 1:
                durable_snapshot = copy.deepcopy(value)
                return
            if save_calls == 2:
                raise ConnectionError('private state store unavailable')

        with patch.object(content_agent, 'tg', side_effect=telegram):
            with self.assertRaisesRegex(RuntimeError, 'checkpoint'):
                content_agent.publish_channel_package(package, persist)
            # The persisted intent survives; recovery must not blindly repeat.
            with self.assertRaisesRegex(RuntimeError, 'manual reconciliation'):
                content_agent.publish_channel_package(durable_snapshot, persist)

        self.assertEqual(len(remotely_accepted), 1,
                         'a failed checkpoint must not cause an automatic duplicate')

    def test_missing_telegram_token_does_not_create_rejected_delivery_intent(self):
        package = self.approved_package()
        with patch.object(content_agent, 'TOKEN', ''), \
             patch.object(content_agent, 'tg') as send, \
             patch.object(content_agent, 'tg_upload') as upload, \
             patch.object(content_agent, 'save_private_package') as persist:
            with self.assertRaises(content_agent.TelegramNotConfiguredError):
                content_agent.publish_channel_package(package, persist)
        send.assert_not_called()
        upload.assert_not_called()
        persist.assert_not_called()
        self.assertNotIn('telegram_delivery_ledger', package.get('publishing', {}))

    @patch.object(content_agent, 'TOKEN', '12345:test-token')
    def test_ambiguous_preview_upload_error_is_not_retried_automatically(self):
        with patch.object(content_agent, 'http', side_effect=TimeoutError('response lost')):
            with self.assertRaises(content_agent.TelegramUploadOutcomeUnknownError):
                content_agent.tg_upload('sendDocument', 'document', 'draft.pdf',
                                         b'pdf-bytes', 123, raise_errors=True)

        content_agent.PRIVATE_QUEUE_STOP.clear()
        content_agent.PRIVATE_QUEUE_WAKE.clear()
        content_agent.PRIVATE_QUEUE_WORKER_DONE.clear()
        self.assertTrue(content_agent.PRIVATE_QUEUE_WORKER_LOCK.acquire(blocking=False))
        claims = []

        def claim_next(*args, **kwargs):
            claims.append(True)
            if len(claims) == 1:
                return {'update_id': '901', 'kind': 'private_message', 'update': {},
                        'status': 'processing'}
            return None

        def process_job(job):
            content_agent.PRIVATE_QUEUE_STOP.set()
            raise content_agent.TelegramUploadOutcomeUnknownError('ambiguous')

        try:
            with patch.object(content_agent.private_intake_queue, 'recover_interrupted', return_value=[]), \
                 patch.object(content_agent.private_intake_queue, 'claim_next', side_effect=claim_next), \
                 patch.object(content_agent.private_intake_queue, 'quarantine',
                              return_value={'status': 'needs_review'}) as quarantine, \
                 patch.object(content_agent.private_intake_queue, 'fail') as fail, \
                 patch.object(content_agent, '_private_queue_fetch', return_value='[]'), \
                 patch.object(content_agent, '_private_queue_put'), \
                 patch.object(content_agent, '_process_private_queue_job', side_effect=process_job), \
                 patch.object(content_agent, 'tg_send') as notify:
                content_agent._private_queue_worker()
        finally:
            content_agent.PRIVATE_QUEUE_STOP.clear()
            content_agent.PRIVATE_QUEUE_WAKE.clear()

        quarantine.assert_called_once()
        fail.assert_not_called()
        notify.assert_called_once()
        self.assertEqual(len(claims), 1)

    def test_queue_worker_finishes_current_job_then_obeys_shutdown_stop(self):
        content_agent.PRIVATE_QUEUE_STOP.clear()
        content_agent.PRIVATE_QUEUE_WAKE.clear()
        content_agent.PRIVATE_QUEUE_WORKER_DONE.clear()
        self.assertTrue(content_agent.PRIVATE_QUEUE_WORKER_LOCK.acquire(blocking=False))
        claims = []

        def claim_next(*args, **kwargs):
            claims.append(True)
            if len(claims) == 1:
                return {'update_id': '1', 'kind': 'channel_post', 'update': {},
                        'status': 'processing'}
            return None

        def process_job(job):
            content_agent.PRIVATE_QUEUE_STOP.set()
            return 'draft-created'

        try:
            with patch.object(content_agent.private_intake_queue, 'recover_interrupted', return_value=[]), \
                 patch.object(content_agent.private_intake_queue, 'claim_next', side_effect=claim_next), \
                 patch.object(content_agent.private_intake_queue, 'complete', return_value=True) as complete, \
                 patch.object(content_agent.private_intake_queue, 'seconds_until_next_retry', return_value=None), \
                 patch.object(content_agent, '_private_queue_fetch', return_value='[]'), \
                 patch.object(content_agent, '_private_queue_put'), \
                 patch.object(content_agent, '_process_private_queue_job', side_effect=process_job):
                content_agent._private_queue_worker()
        finally:
            content_agent.PRIVATE_QUEUE_STOP.clear()
            content_agent.PRIVATE_QUEUE_WAKE.clear()

        self.assertEqual(len(claims), 1)
        complete.assert_called_once()
        self.assertTrue(content_agent.PRIVATE_QUEUE_WORKER_DONE.is_set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
