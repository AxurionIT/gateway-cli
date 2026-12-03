import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding',
                       'effort': 'high', 'storage': 'env'}
        patches = [patch.object(cli, 'config', return_value=self.config),
                   patch.object(cli, 'get_key', return_value='secret'),
                   patch.object(cli.updater, 'background'),
                   patch.object(cli.subprocess, 'call', return_value=0),
                   patch.object(cli.shutil, 'which', return_value='/bin/harness'),
                   patch.object(cli, 'codex_home', return_value=self.home),
                   patch.object(cli, 'write_profile')]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for name in ('opencode', 'pi', 'claude'):
            p = patch.object(cli.HARNESSES[name], 'configured', return_value=True)
            p.start()
            self.addCleanup(p.stop)

    def run_cli(self, *args):
        with contextlib.redirect_stderr(io.StringIO()):
            return cli.main(['--home', str(self.home), *args])

    def test_continue_default_and_explicit(self):
        for name, expected in [('codex', ['resume', '--last']), ('opencode', ['--continue']),
                               ('pi', ['--continue']), ('claude', ['--continue'])]:
            for explicit in (False, True):
                with self.subTest(name=name, explicit=explicit):
                    self.config['default_harness'] = name
                    self.assertEqual(self.run_cli(*([name] if explicit else []), 'continue'), 0)
                    command = cli.subprocess.call.call_args.args[0]
                    self.assertEqual(command[-len(expected):], expected)
                    self.assertNotIn('astra-coding', command)
                    self.assertNotIn('--effort', command)
                    if name != 'codex':
                        env = cli.subprocess.call.call_args.kwargs['env']
                        self.assertEqual(env['ANTHROPIC_AUTH_TOKEN' if name == 'claude' else 'AXURION_API_KEY'], 'secret')
                    else:
                        self.assertIn('axurion', command)

    def test_resume_picker_and_id(self):
        for name, picker, target in [('codex', ['resume'], ['resume', 'abc']),
                                      ('pi', ['--resume'], ['--session', 'abc']),
                                      ('claude', ['--resume'], ['--resume', 'abc']),
                                      ('opencode', None, ['--session', 'abc'])]:
            self.config['default_harness'] = name
            for explicit in (False, True):
                prefix = [name] if explicit else []
                with self.subTest(name=name, explicit=explicit):
                    cli.subprocess.call.reset_mock()
                    self.assertEqual(self.run_cli(*prefix, 'resume'), 0)
                    if picker:
                        self.assertEqual(cli.subprocess.call.call_args.args[0][-len(picker):], picker)
                    else:
                        self.assertEqual(cli.subprocess.call.call_args.args[0][-1], '--standalone')
                    self.assertEqual(self.run_cli(*prefix, 'resume', 'abc'), 0)
                    self.assertEqual(cli.subprocess.call.call_args.args[0][-len(target):], target)

    def test_existing_native_passthrough(self):
        self.assertEqual(self.run_cli('codex', 'resume', '--last'), 0)
        command = cli.subprocess.call.call_args.args[0]
        self.assertEqual(command[-2:], ['resume', '--last'])
        self.assertNotIn('astra-coding', command)
        self.assertNotIn('model_reasoning_effort="high"', command)
        self.assertEqual(self.run_cli('opencode', '--', '--continue'), 0)
        self.assertEqual(cli.subprocess.call.call_args.args[0][-1], '--continue')

    def test_explicit_overrides(self):
        self.assertEqual(self.run_cli('codex', '--model', 'other', '--effort', 'low', 'continue'), 0)
        command = cli.subprocess.call.call_args.args[0]
        self.assertIn('other', command)
        self.assertIn('model_reasoning_effort="low"', command)
        self.assertEqual(self.run_cli('opencode', '--model', 'other', '--effort', 'low', 'continue'), 1)

    def test_native_resume_flags_preserve_defaults(self):
        cases = [('codex', ['resume', '--last']), ('codex', ['--cd', '/work', 'resume', '--all']), ('codex', ['--worktree', 'resume', '--last']),
                 ('claude', ['--bare', '--continue']),
                 ('opencode', ['-c']), ('opencode', ['--session=abc']),
                 ('pi', ['-r']), ('pi', ['--session', 'abc']),
                 ('claude', ['-c']), ('claude', ['--resume=abc'])]
        for name, native in cases:
            with self.subTest(name=name, native=native):
                self.assertEqual(self.run_cli(name, '--', *native), 0)
                command = cli.subprocess.call.call_args.args[0]
                self.assertEqual(command[-len(native):], native)
                self.assertNotIn('astra-coding', command)
                if name == 'opencode':
                    env = cli.subprocess.call.call_args.kwargs['env']
                    self.assertEqual(env.get('OPENCODE_CONFIG_CONTENT'), os.environ.get('OPENCODE_CONFIG_CONTENT'))

    def test_native_values_and_prompts_are_not_resume_flags(self):
        cases = [('codex', ['--cd', 'resume']), ('opencode', ['--prompt=--continue']),
                 ('pi', ['--system-prompt', '--resume']), ('claude', ['--system-prompt', '--resume']),
                 ('claude', ['--session-id', 'abc']), ('pi', ['--session-id', 'abc']),
                 ('opencode', ['--', '--continue'])]
        for name, native in cases:
            with self.subTest(name=name, native=native):
                self.assertFalse(cli.native_resume(name, native))

    def test_yolo_and_extra_flags_keep_resume_semantics(self):
        self.assertEqual(self.run_cli('codex', 'continue', '--yolo', '--all'), 0)
        command=cli.subprocess.call.call_args.args[0]
        self.assertIn('--dangerously-bypass-approvals-and-sandbox',command)
        self.assertEqual(command[-3:],['resume','--last','--all'])
        self.assertNotIn('astra-coding',command)
        self.assertEqual(self.run_cli('opencode', 'resume', '--yolo'),0)
        self.assertIn('--auto',cli.subprocess.call.call_args.args[0])

    def test_opencode_resume_overrides_require_native_ui(self):
        cli.subprocess.call.reset_mock()
        self.assertEqual(self.run_cli('opencode', '--effort', 'low', 'continue'), 1)
        cli.subprocess.call.assert_not_called()
        self.assertEqual(self.run_cli('opencode', '--effort', 'low', '--', '--session', 'abc'), 1)
        cli.subprocess.call.assert_not_called()

    def test_default_resume_accepts_yolo(self):
        self.assertEqual(self.run_cli('continue', '--yolo'), 0)
        self.assertIn('--auto', cli.subprocess.call.call_args.args[0])
        self.assertEqual(self.run_cli('resume', 'abc', '--yolo'), 0)
        self.assertIn('--auto', cli.subprocess.call.call_args.args[0])

    def test_native_yolo_resume_and_prompt_value(self):
        self.assertTrue(cli.native_resume('opencode', ['--yolo', '--continue']))
        self.assertEqual(self.run_cli('opencode', '--', '--yolo', '--continue'), 0)
        env = cli.subprocess.call.call_args.kwargs['env']
        self.assertEqual(env.get('OPENCODE_CONFIG_CONTENT'), os.environ.get('OPENCODE_CONFIG_CONTENT'))
        self.assertEqual(self.run_cli('opencode', 'continue', '--prompt=--yolo'), 0)
        self.assertEqual(cli.subprocess.call.call_args.args[0][-1:], ['--prompt=--yolo'])
        self.assertNotIn('--auto', cli.subprocess.call.call_args.args[0])

    def test_unknown_option_value_is_not_removed_as_wrapper_flag(self):
        self.assertEqual(self.run_cli('opencode', 'continue', '--unknown', '--yolo'), 0)
        command = cli.subprocess.call.call_args.args[0]
        self.assertEqual(command[-2:], ['--unknown', '--yolo'])
        self.assertNotIn('--auto', command)

    def test_resume_rejects_native_model_and_effort_overrides(self):
        for extra in (['--model', 'other'], ['--model=other'], ['-m', 'other'], ['--effort', 'low']):
            with self.subTest(extra=extra):
                cli.subprocess.call.reset_mock()
                self.assertEqual(self.run_cli('opencode', 'continue', *extra), 1)
                cli.subprocess.call.assert_not_called()

    def test_implicit_default_is_opencode(self):
        self.assertEqual(self.run_cli('continue'), 0)
        self.assertEqual(cli.subprocess.call.call_args.args[0][-1], '--continue')
