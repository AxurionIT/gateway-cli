import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli


class OpenCodeLaunchRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        config = {'base_url': 'https://example.invalid/v1', 'model': 'model', 'effort': 'high', 'storage': 'env'}
        patches = [patch.dict(os.environ, {}, clear=True), patch.object(cli, 'config', return_value=config),
                   patch.object(cli, 'get_key', return_value='secret'), patch.object(cli, 'request'), patch.object(cli.updater, 'background'),
                   patch.object(cli.subprocess, 'call', return_value=0),
                   patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'),
                   patch.object(cli.HARNESSES['opencode'], 'configured', return_value=True)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def launch(self, *args):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = cli.main(['--home', str(self.home), '--no-orchestrator', *args])
        return rc, err.getvalue()

    def test_wrapper_yolo_rejects_explicit_false_auto(self):
        for options in (['--auto=false'], ['--auto', 'false'], ['--no-auto']):
            for prefix in ([], ['run']):
                with self.subTest(options=options, prefix=prefix):
                    rc, warning = self.launch('--yolo', 'opencode', '--', *prefix, *options)
                    self.assertEqual(rc, 1)
                    self.assertIn('--auto', warning)
                    cli.subprocess.call.assert_not_called()

    def test_wrapper_yolo_reuses_true_auto(self):
        for options in (['--auto=true'], ['--auto', 'yes'], ['--auto']):
            with self.subTest(options=options):
                rc, warning = self.launch('--yolo', 'opencode', '--', 'run', *options, 'hello')
                self.assertEqual(rc, 0)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', 'run', *options, 'hello'])
                self.assertIn('YOLO ativo', warning)

    def test_native_commands_preserve_target_and_do_not_inject_gateway(self):
        os.environ['AXURION_API_KEY'] = 'inherited-secret'
        os.environ['OPENCODE_PASSWORD'] = 'server-password'
        with patch.object(cli.HARNESSES['opencode'], 'configured', return_value=False):
            for args in (['reload'], ['debug', 'config', '--server', 'http://example.test'],
                         ['auth', 'list', '--server', 'http://example.test'], ['models']):
                with self.subTest(args=args):
                    cli.get_key.reset_mock()
                    rc, _ = self.launch('opencode', '--', *args)
                    self.assertEqual(rc, 0)
                    self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])
                    env = cli.subprocess.call.call_args.kwargs['env']
                    self.assertNotIn('AXURION_API_KEY', env)
                    self.assertNotIn('OPENCODE_CONFIG_CONTENT', env)
                    self.assertEqual(env['OPENCODE_PASSWORD'], 'server-password')
                    cli.get_key.assert_not_called()

    def test_explicit_shared_and_server_strip_inherited_key_without_local_setup(self):
        os.environ['AXURION_API_KEY'] = 'inherited-secret'
        os.environ['OPENCODE_PASSWORD'] = 'server-password'
        with patch.object(cli.HARNESSES['opencode'], 'configured', return_value=False):
            for args in (['--no-standalone'], ['run', '--server', 'http://example.test']):
                with self.subTest(args=args):
                    cli.get_key.reset_mock()
                    rc, warning = self.launch('opencode', '--', *args)
                    self.assertEqual(rc, 0)
                    env = cli.subprocess.call.call_args.kwargs['env']
                    self.assertNotIn('AXURION_API_KEY', env)
                    self.assertEqual(env['OPENCODE_PASSWORD'], 'server-password')
                    self.assertIn('servidor', warning)
                    cli.get_key.assert_not_called()

    def test_root_yolo_false_after_managed_prefix_does_not_activate_permissions(self):
        for prefix in (['--agent', 'build'], ['--model', 'model'], ['--no-orchestrator']):
            with self.subTest(prefix=prefix):
                rc, warning = self.launch('opencode', *prefix, '--yolo', 'false')
                self.assertEqual(rc, 0)
                self.assertNotIn('YOLO ativo', warning)
                self.assertNotIn('--auto', cli.subprocess.call.call_args.args[0])

    def test_invalid_managed_model_and_effort_are_rejected(self):
        for args in (['--effort', 'invalid'], ['--effort='], ['--effort', ''],
                     ['--model='], ['--model', ''], ['--model'], ['--effort']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', *args)
                self.assertEqual(rc, 1)
                self.assertTrue('model' in warning.lower() or 'effort' in warning.lower())
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_empty_global_model_is_rejected(self):
        rc, warning = self.launch('--model', '', 'opencode')
        self.assertNotEqual(rc, 0)
        self.assertIn('modelo', warning.lower())
        cli.subprocess.call.assert_not_called()
        cli.get_key.assert_not_called()

    def test_native_model_after_run_or_mini_on_resume_is_preserved(self):
        for args in (['run', '--continue', '--model', 'provider/model'],
                     ['run', '--continue', '-m', 'provider/model'],
                     ['mini', '--session', 'ses_1', '--model', 'provider/model']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', *args)
                self.assertEqual(rc, 0, warning)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *args])
                self.assertNotIn('model', json.loads(cli.subprocess.call.call_args.kwargs['env'].get('OPENCODE_CONFIG_CONTENT', '{}')))

    def test_managed_signal_exit_status_is_normalized(self):
        cli.subprocess.call.return_value = -2
        for args in ([], ['run', 'hello']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', *args)
                self.assertEqual(rc, 130)

    def test_help_after_native_positionals_remains_in_argv(self):
        for args in (['run', '--help'], ['run', 'message', '--help'],
                     ['--prompt=--help'], ['--', '--help'], ['directory', '--help']):
            with self.subTest(args=args):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc, _ = self.launch('opencode', *args)
                self.assertEqual(rc, 0)
                self.assertNotIn('usage:', out.getvalue().lower())
                expected = args[1:] if args[:1] == ['--'] else args
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *expected])

    def test_root_yolo_false_does_not_activate_permissions(self):
        rc, warning = self.launch('opencode', '--yolo', 'false')
        self.assertEqual(rc, 0)
        self.assertNotIn('YOLO ativo', warning)
        self.assertNotIn('--auto', cli.subprocess.call.call_args.args[0])

    def test_ambiguous_root_and_conflicting_server_flags_are_rejected(self):
        for args in (['--unknown', 'reload'], ['--server', 'http://example.test', '--standalone'],
                     ['--standalone', '--no-standalone'], ['--standalone=invalid']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 1)
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_direct_native_passthrough_strips_gateway_key(self):
        os.environ['AXURION_API_KEY'] = 'inherited-secret'
        os.environ['OPENCODE_PASSWORD'] = 'server-password'
        rc, _ = self.launch('plugin', 'list')
        self.assertEqual(rc, 0)
        env = cli.subprocess.call.call_args.kwargs['env']
        self.assertNotIn('AXURION_API_KEY', env)
        self.assertEqual(env['OPENCODE_PASSWORD'], 'server-password')

    def test_negated_boolean_does_not_remove_isolation(self):
        rc, _ = self.launch('opencode', '--', '--no-auto')
        self.assertEqual(rc, 0)
        self.assertIn('--standalone', cli.subprocess.call.call_args.args[0])

    def test_unknown_option_cannot_hide_server(self):
        for args in (['--unknown', '--server', 'http://example.test'], ['run', '--unknown', '--server=http://example.test']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 1)
                self.assertIn('--server', warning)
                cli.subprocess.call.assert_not_called()

    def test_session_list_accepts_explicit_server(self):
        args = ['session', 'list', '--server', 'http://example.test']
        rc, warning = self.launch('opencode', '--', *args)
        self.assertEqual(rc, 0)
        self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])
        self.assertIn('credencial', warning)
        cli.get_key.assert_not_called()

    def test_unknown_option_alone_does_not_disable_isolation(self):
        rc, _ = self.launch('opencode', '--', 'run', '--unknown')
        self.assertEqual(rc, 0)
        self.assertIn('--standalone', cli.subprocess.call.call_args.args[0])

    def test_standalone_false_is_respected_with_warning(self):
        for args in (['--no-standalone'], ['--standalone=false'], ['--standalone', 'off']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0)
                command = cli.subprocess.call.call_args.args[0]
                self.assertNotIn('--standalone', command if len(args) == 1 else command[:1])
                self.assertEqual(command[1:], args)
                self.assertIn('compartilhado', warning)
                self.assertIn('servidor', warning)

    def test_standalone_false_warns_about_possible_new_server(self):
        rc, warning = self.launch('opencode', '--', 'run', '--no-standalone', 'hello')
        self.assertEqual(rc, 0)
        env = cli.subprocess.call.call_args.kwargs['env']
        self.assertNotIn('AXURION_API_KEY', env)
        self.assertNotIn('OPENCODE_CONFIG_CONTENT', env)
        self.assertIn('novo servidor', warning)
        cli.get_key.assert_not_called()

    def test_models_and_reload_preserve_native_target(self):
        for name in ('models', 'reload'):
            with self.subTest(name=name):
                rc, _ = self.launch('opencode', '--', name)
                self.assertEqual(rc, 0)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', name])

    def test_resume_boolean_values(self):
        for args, expected in ((['--continue=false'], False), (['--no-continue'], False),
                               (['--auto', 'false', '--continue'], True)):
            with self.subTest(args=args):
                self.assertEqual(cli.native_resume('opencode', args), expected)
        rc, _ = self.launch('opencode', '--', '--continue=false')
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(cli.subprocess.call.call_args.kwargs['env']['OPENCODE_CONFIG_CONTENT'])['model'], 'axurion/model')

    def test_run_native_yolo_false_preserved_without_warning(self):
        rc, warning = self.launch('opencode', 'run', '--yolo', 'false', 'hello')
        self.assertEqual(rc, 0)
        self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', 'run', '--yolo', 'false', 'hello'])
        self.assertNotIn('YOLO ativo', warning)

    def test_run_cluster_cf_preserves_argv_and_warns_for_auto(self):
        for auto, warned in ((['--auto'], True), (['--auto=false'], False), (['--auto', 'false'], False)):
            with self.subTest(auto=auto):
                args = ['run', '-cf', 'a.txt', *auto, 'hello']
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0, warning)
                self.assertEqual('YOLO ativo' in warning, warned)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *args])
                env = cli.subprocess.call.call_args.kwargs['env']
                self.assertNotIn('model', json.loads(env.get('OPENCODE_CONFIG_CONTENT', '{}')))

    def test_run_cluster_cf_filename_false_still_resumes(self):
        args = ['run', '-cf', 'false', '--auto', 'hello']
        rc, warning = self.launch('opencode', '--', *args)
        self.assertEqual(rc, 0, warning)
        self.assertIn('YOLO ativo', warning)
        self.assertNotIn('model', json.loads(cli.subprocess.call.call_args.kwargs['env'].get('OPENCODE_CONFIG_CONTENT', '{}')))
        self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *args])

    def test_run_cluster_cf_keeps_external_server_and_yolo_protections(self):
        args = ['run', '-cf', 'a.txt', '--server', 'http://example.test', '--auto']
        rc, warning = self.launch('opencode', '--', *args)
        self.assertEqual(rc, 0, warning)
        self.assertIn('YOLO ativo', warning)
        self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])
        self.assertNotIn('AXURION_API_KEY', cli.subprocess.call.call_args.kwargs['env'])
        cli.get_key.assert_not_called()
        rc, warning = self.launch('--yolo', 'opencode', '--', 'run', '-cf', 'a.txt', '--auto=false')
        self.assertEqual(rc, 1)
        self.assertIn('conflit', warning)
        cli.subprocess.call.assert_not_called()

    def test_run_cluster_cf_does_not_consume_later_wrapper_yolo(self):
        args = ['run', '-cf', 'a.txt', '--yolo', 'hello']
        rc, warning = self.launch('opencode', *args)
        self.assertEqual(rc, 0, warning)
        self.assertIn('YOLO ativo', warning)
        self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', 'run', '--auto', '-cf', 'a.txt', 'hello'])

    def test_unrecognized_clusters_do_not_hide_security_flags(self):
        for cluster in ('-cx', '-fc', '-cm=x'):
            with self.subTest(cluster=cluster):
                rc, warning = self.launch('opencode', '--', 'run', cluster, '--auto')
                self.assertEqual(rc, 1)
                self.assertIn('ambígu', warning)
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_native_auto_and_no_plugins_permission_warnings(self):
        for args in (['--', '--auto'], ['--no-plugins', '--dangerously-skip-permissions'],
                     ['--', '--no-plugins=false', '--auto=true'], ['run', '--auto', 'yes']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', *args)
                self.assertEqual(rc, 0, warning)
                self.assertIn('YOLO ativo', warning)
                expected = args[1:] if args[0] == '--' else args
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *expected])

    def test_permission_flags_false_values_and_native_separator_do_not_warn(self):
        for args in (['--', '--auto=false'], ['--', '--auto', 'false'], ['--', '--no-auto'],
                     ['--no-plugins', '--dangerously-skip-permissions=false'],
                     ['--prompt=--auto'], ['run', '--file=--auto'], ['run', '--', '--auto'],
                     ['--unknown', '--', '--auto'], ['--', '--', '--dangerously-skip-permissions']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', *args)
                self.assertEqual(rc, 0, warning)
                self.assertNotIn('YOLO ativo', warning)
                expected = args[1:] if args[0] == '--' else args
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', '--standalone', *expected])

    def test_unknown_option_cannot_hide_permission_flag(self):
        for args in (['--unknown', '--auto'], ['run', '--unknown', '--dangerously-skip-permissions'],
                     ['--unknown', '--yolo=false']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 1)
                self.assertIn('ambígu', warning)
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_native_dangerously_skip_permissions_warns_only_when_true(self):
        for args, warned in ((['--dangerously-skip-permissions'], True),
                             (['run', '--dangerously-skip-permissions=yes'], True),
                             (['--dangerously-skip-permissions=false'], False),
                             (['--no-dangerously-skip-permissions'], False),
                             (['--prompt=--dangerously-skip-permissions'], False)):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0)
                self.assertEqual('YOLO ativo' in warning, warned)

    def test_external_server_warns_and_does_not_configure_remote(self):
        rc, warning = self.launch('opencode', '--', 'run', '--server', 'http://example.test', 'hello')
        self.assertEqual(rc, 0)
        command = cli.subprocess.call.call_args.args[0]
        self.assertNotIn('--standalone', command)
        for word in ('servidor', 'credencial', 'provider', 'modelo', 'plugins'):
            self.assertIn(word, warning.lower())
        self.assertNotIn('secret', warning)
        self.assertNotIn('secret', json.dumps(command))
        cli.request.assert_not_called()
        cli.get_key.assert_not_called()
        self.assertNotIn('AXURION_API_KEY', cli.subprocess.call.call_args.kwargs['env'])

    def test_models_explicit_server_warns_without_local_secrets(self):
        rc, warning = self.launch('opencode', '--', 'models', '--server', 'http://example.test')
        self.assertEqual(rc, 0)
        self.assertIn('credencial', warning)
        cli.get_key.assert_not_called()

    def test_external_server_does_not_require_local_integration(self):
        with patch.object(cli.HARNESSES['opencode'], 'configured', return_value=False):
            rc, warning = self.launch('opencode', '--', '--server', 'http://example.test')
        self.assertEqual(rc, 0)
        self.assertIn('credencial', warning)
        cli.request.assert_not_called()
        cli.get_key.assert_not_called()

    def test_wrapper_yolo_rejects_negated_native_alias(self):
        rc, warning = self.launch('--yolo', 'opencode', '--', '--no-yolo')
        self.assertEqual(rc, 1)
        self.assertIn('conflit', warning)
        cli.subprocess.call.assert_not_called()

    def test_native_yolo_false_does_not_warn(self):
        for args in (['--yolo=false'], ['--no-yolo'], ['--yolo', 'off']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0)
                self.assertNotIn('YOLO ativo', warning)
                self.assertIn('--standalone', cli.subprocess.call.call_args.args[0])

    def test_server_inside_attached_value_or_after_separator_is_not_server(self):
        for args in (['run', '--file=--server', 'hello'], ['run', '--', '--server']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0)
                self.assertIn('--standalone', cli.subprocess.call.call_args.args[0])
                self.assertNotIn('credencial', warning)

    def test_server_after_missing_string_value_is_not_hidden(self):
        rc, warning = self.launch('opencode', '--', 'run', '--file', '--server', 'http://example.test')
        self.assertEqual(rc, 0)
        self.assertNotIn('--standalone', cli.subprocess.call.call_args.args[0])
        self.assertIn('credencial', warning)

    def test_local_only_subcommand_does_not_receive_standalone(self):
        for args in (['serve'], ['service', 'status'], ['mcp', 'add', 'demo', '--', 'cmd', '--server']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', '--', *args)
                self.assertEqual(rc, 0)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])


class OpenCodeBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        for p in (patch.dict(os.environ, {'AXURION_API_KEY': 'inherited', 'OPENCODE_PASSWORD': 'password'}, clear=True),
                  patch.object(cli.updater, 'background'), patch.object(cli, 'request', side_effect=AssertionError('network')),
                  patch.object(cli, 'get_key', side_effect=AssertionError('key')),
                  patch.object(cli.subprocess, 'call', return_value=0),
                  patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode')):
            p.start(); self.addCleanup(p.stop)

    def launch(self, *args):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                rc = cli.main(['--home', str(self.home), *args])
        except SystemExit as exc:
            rc = exc.code
        return rc, err.getvalue()

    def test_wrapper_overrides_with_external_server_are_rejected(self):
        for args in (['opencode', '--model', 'other', '--server', 'http://example.test'],
                     ['opencode', '--effort=high', '--server', 'http://example.test'],
                     ['--model', 'other', 'opencode', '--server', 'http://example.test'],
                     ['--effort', 'high', 'opencode', '--no-standalone']):
            with self.subTest(args=args):
                rc, warning = self.launch(*args)
                self.assertEqual(rc, 1)
                self.assertIn('servidor', warning.lower())
                self.assertIn('model', warning.lower())
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_native_command_signal_exit_status_is_normalized(self):
        cli.subprocess.call.return_value = -2
        rc, _ = self.launch('opencode', 'reload')
        self.assertEqual(rc, 130)

    def test_opencode_help_works_without_gateway_configuration(self):
        for flag in ('--help', '-h'):
            with self.subTest(flag=flag):
                out = io.StringIO()
                err = io.StringIO()
                try:
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        rc = cli.main(['--home', str(self.home), 'opencode', flag])
                except SystemExit as exc:
                    rc = exc.code
                self.assertEqual(rc, 0, err.getvalue())
                self.assertIn('usage:', out.getvalue().lower())
                cli.subprocess.call.assert_not_called()
                cli.get_key.assert_not_called()

    def test_wrapper_help_after_wrapper_options_needs_no_configuration(self):
        for prefix in (['--model', 'x'], ['--model=x', '--effort', 'high'],
                       ['--agent', 'build', '--no-orchestrator'], ['--yolo']):
            for flag in ('--help', '-h'):
                with self.subTest(prefix=prefix, flag=flag):
                    out = io.StringIO(); err = io.StringIO()
                    try:
                        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                            rc = cli.main(['--home', str(self.home), 'opencode', *prefix, flag])
                    except SystemExit as exc:
                        rc = exc.code
                    self.assertEqual(rc, 0, err.getvalue())
                    self.assertIn('usage:', out.getvalue().lower())
                    cli.subprocess.call.assert_not_called()
                    cli.get_key.assert_not_called()

    def test_help_after_native_subcommand_is_passed_through(self):
        for args in (['reload', '--help'], ['debug', 'config', '-h'], ['--agent', 'build', 'reload', '--help']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', *args)
                self.assertEqual(rc, 0)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])

    def test_help_as_value_or_after_separator_is_not_wrapper_help(self):
        for args in (['--prompt=--help', '--server', 'http://example.test'],
                     ['--server', '--help'], ['--unknown', '--help'],
                     ['reload', '--', '--help']):
            with self.subTest(args=args):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.launch('opencode', *args)
                self.assertNotIn('usage:', out.getvalue().lower())
                if args[0] == 'reload':
                    self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])

    def test_external_signal_exit_status_is_normalized(self):
        cli.subprocess.call.return_value = -2
        for args in (['--server', 'http://example.test'], ['--no-standalone']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', *args)
                self.assertEqual(rc, 130)

    def test_native_commands_empty_home_preserve_original_prefix(self):
        for args in (['reload'], ['debug', 'config', '--server', 'http://example.test'],
                     ['--agent', 'someagent', 'reload'], ['--model', 'some-model', 'reload']):
            with self.subTest(args=args):
                rc, _ = self.launch('opencode', *args)
                self.assertEqual(rc, 0)
                self.assertEqual(cli.subprocess.call.call_args.args[0], ['/bin/axurion-opencode', *args])
                env = cli.subprocess.call.call_args.kwargs['env']
                self.assertNotIn('AXURION_API_KEY', env)
                self.assertEqual(env['OPENCODE_PASSWORD'], 'password')

    def test_server_options_natural_empty_home(self):
        for args in (['--server', 'http://example.test'], ['--no-standalone']):
            with self.subTest(args=args):
                rc, warning = self.launch('opencode', *args)
                self.assertEqual(rc, 0)
                self.assertIn('servidor', warning)
                env = cli.subprocess.call.call_args.kwargs['env']
                self.assertNotIn('AXURION_API_KEY', env)
                self.assertEqual(env['OPENCODE_PASSWORD'], 'password')

    def test_yolo_false_after_wrapper_options(self):
        # Explicit server keeps these managed launches independent of local setup.
        for prefix in (['--agent', 'build'], ['--no-orchestrator']):
            with self.subTest(prefix=prefix):
                rc, warning = self.launch('opencode', *prefix, '--yolo', 'false', '--server', 'http://example.test')
                self.assertEqual(rc, 0)
                self.assertNotIn('YOLO ativo', warning)
                self.assertNotIn('--auto', cli.subprocess.call.call_args.args[0])

    def test_natural_attached_boolean_flags(self):
        for flag in ('--continue=false', '--yolo=false'):
            with self.subTest(flag=flag):
                rc, warning = self.launch('opencode', flag, '--server', 'http://example.test')
                self.assertEqual(rc, 0)
                self.assertNotIn('YOLO ativo', warning)
                self.assertIn(flag, cli.subprocess.call.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
