import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class BotAutorestartWorkflowTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / '.github' / 'workflows' / name).read_text(encoding='utf-8')

    def supervisor_script(self):
        source = self.read('bot-supervisor.yml').splitlines()
        run_index = next(i for i, line in enumerate(source) if line.strip() == 'run: |')
        run_indent = len(source[run_index]) - len(source[run_index].lstrip())
        script = []
        for line in source[run_index + 1:]:
            if line.strip() and len(line) - len(line.lstrip()) <= run_indent:
                break
            script.append(line[run_indent + 2:] if line.strip() else '')
        return '\n'.join(script).replace('${{ github.repository }}', 'owner/repository')

    def run_supervisor(self, state, dispatch_exit=0, run_list_exit=0):
        with tempfile.TemporaryDirectory() as temp:
            bindir = Path(temp) / 'bin'
            bindir.mkdir()
            gh = bindir / 'gh'
            gh.write_text('''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [[ "$1" == "workflow" && "$2" == "list" ]]; then
  printf '[{"path":".github/workflows/signals.yml","state":"%s"}]\\n' "$GH_STATE"
elif [[ "$1" == "run" && "$2" == "list" ]]; then
  if [[ "${GH_RUN_LIST_EXIT:-0}" != "0" ]]; then exit "$GH_RUN_LIST_EXIT"; fi
  echo 0
elif [[ "$1" == "workflow" && "$2" == "run" ]]; then
  exit "$GH_DISPATCH_EXIT"
fi
''', encoding='utf-8')
            gh.chmod(0o755)
            jq = bindir / 'jq'
            jq.write_text('''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if '-r' in args:
    index = args.index('--arg')
    path = args[index + 2]
    rows = json.load(sys.stdin)
    print(next((row.get('state', '') for row in rows if row.get('path') == path), ''))
''', encoding='utf-8')
            jq.chmod(0o755)
            log = Path(temp) / 'gh.log'
            env = os.environ.copy()
            env.update({
                'PATH': str(bindir) + os.pathsep + env.get('PATH', ''),
                'GH_LOG': str(log),
                'GH_STATE': state,
                'GH_DISPATCH_EXIT': str(dispatch_exit),
                'GH_RUN_LIST_EXIT': str(run_list_exit),
                'GH_TOKEN': 'test-token',
                'EVENT_WORKFLOW': 'signals',
                'EVENT_CONCLUSION': '',
                'ALERT_TOKEN': '',
                'ALERT_CHAT_ID': '123',
            })
            result = subprocess.run(['bash', '-c', self.supervisor_script()],
                                    text=True, capture_output=True, env=env)
            return result, log.read_text(encoding='utf-8') if log.exists() else ''

    def test_workers_run_nearly_six_hours_and_are_scheduled_every_six_hours(self):
        for name, command, job_timeout in (
            ('signals.yml', 'timeout 21420 python3 bot.py', 359),
            ('run2.yml', 'timeout 21420 python3 bot2.py', 359),
            ('content-agent.yml', 'timeout 20400 python3 content_agent.py', 350),
        ):
            with self.subTest(workflow=name):
                source = self.read(name)
                self.assertIn("cron: '17 */6 * * *'", source)
                self.assertIn(f'timeout-minutes: {job_timeout}', source)
                self.assertIn(command, source)
                self.assertIn('cancel-in-progress: false', source)

    def test_sessions_workflow_is_manual_only(self):
        source = self.read('sessions.yml')
        self.assertIn('workflow_dispatch:', source)
        self.assertNotIn('schedule:', source)

    def test_content_loop_receives_a_graceful_exit_deadline(self):
        source = self.read('content-agent.yml')
        self.assertIn("CONTENT_RUN_SECONDS: '19800'", source)
        self.assertIn("CONTENT_SHUTDOWN_GRACE_SECONDS: '480'", source)
        self.assertIn('CONTENT_STAGING_REPO: Mbms-1356/mahdi-', source)
        self.assertIn('verify-private-staging:', source)
        self.assertIn('needs: verify-private-staging', source)
        self.assertIn('GH_STAGING_PAT', source)

    def test_supervisor_checks_for_missing_workers_hourly_and_after_completion(self):
        source = self.read('bot-supervisor.yml')
        self.assertIn('workflow_run:', source)
        self.assertIn('workflows: [signals, run2, content-agent]', source)
        self.assertIn("cron: '23 * * * *'", source)
        self.assertIn('gh workflow run "$workflow.yml" --repo "$repo" --ref main', source)
        self.assertIn('gh workflow list --all', source)
        self.assertIn('Skipping $workflow because it is not active', source)
        self.assertIn('if ! gh workflow run', source)
        self.assertIn("^[0-9]+:[A-Za-z0-9_-]+$", source)

    def test_supervisor_trims_edge_whitespace_but_rejects_internal_token_whitespace(self):
        script = self.supervisor_script()
        start = script.index('ALERT_TOKEN="$(printf')
        end = script.index('ALERT_CHAT_ID=', start)
        normalize = script[start:end]
        for token, expected in (
            ('  12345:Abc_def-9  ', 'RESULT=<12345:Abc_def-9>'),
            ('12345:Abc\ndef-9', 'RESULT=<>'),
        ):
            with self.subTest(token=token):
                env = os.environ.copy()
                env['ALERT_TOKEN'] = token
                result = subprocess.run(
                    ['bash', '-c', normalize + '\nprintf "RESULT=<%s>\\n" "$ALERT_TOKEN"'],
                    text=True, capture_output=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)

    def test_supervisor_skips_disabled_workflow_without_dispatch(self):
        result, log = self.run_supervisor('disabled_manually')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Skipping signals because it is not active', result.stdout)
        self.assertNotIn('workflow run', log)

    def test_supervisor_continues_after_dispatch_failure(self):
        result, log = self.run_supervisor('active', dispatch_exit=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Dispatch failed for signals', result.stdout)
        self.assertIn('workflow run signals.yml', log)

    def test_supervisor_does_not_dispatch_when_run_status_lookup_fails(self):
        result, log = self.run_supervisor('active', run_list_exit=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Could not read active run state for signals', result.stdout)
        self.assertNotIn('workflow run signals.yml', log)


if __name__ == '__main__':
    unittest.main()
