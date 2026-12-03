import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli


class OrchestratorCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env'}
        self.env = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.home/'xdg')}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        for p in (patch.object(cli, 'config', return_value=self.config),
                  patch.object(cli, 'get_key', return_value='secret'),
                  patch.object(cli, 'request', return_value=({'data': [{'id': 'astra-coding'}]}, 1)),
                  patch.object(cli.updater, 'background'),
                  patch.object(cli.subprocess, 'call', return_value=0),
                  patch.object(cli.HARNESSES['opencode'], 'configured', return_value=True),
                  patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'),
                  patch.object(cli.orchestrator_kit, 'install', return_value=self.home/'orchestrator-kit'/'v1')):
            p.start()
            self.addCleanup(p.stop)

    def run_cli(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), *args])
        self.assertEqual(result, 0)
        return cli.subprocess.call.call_args.args[0], cli.subprocess.call.call_args.kwargs['env'], err.getvalue()

    def test_unconfigured_fork_requires_integration_without_requesting_catalogue(self):
        with patch.object(cli.HARNESSES['opencode'], 'configured', return_value=False), \
             patch.object(cli.sys.stdin, 'isatty', return_value=False), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(['--home', str(self.home), '--no-orchestrator']), 1)
            cli.request.assert_not_called()
            cli.subprocess.call.assert_not_called()

    def test_existing_provider_settings_survive_activation_and_opt_out(self):
        for args in [(), ('--no-orchestrator',), ('continue',)]:
            with self.subTest(args=args):
                provider = {'settings': {'baseURL': 'https://custom.invalid', 'apiKey': 'custom'}, 'models': {'other': {'name': 'Mine'}}}
                os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({'providers': {'axurion': provider}})
                _, env, _ = self.run_cli(*args)
                actual = json.loads(env['OPENCODE_CONFIG_CONTENT'])['providers']['axurion']
                self.assertEqual(actual['settings'], provider['settings'])
                self.assertEqual(actual['models']['other'], provider['models']['other'])

    def test_launch_preserves_inline_and_adds_plugin(self):
        os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({'plugins': ['other'], 'custom': True, 'model': 'custom/model'})
        command, env, _ = self.run_cli('opencode')
        self.assertEqual(command, ['/bin/axurion-opencode', '--standalone'])
        config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        self.assertEqual(config['model'], 'axurion/astra-coding')
        self.assertTrue(config['custom'])
        self.assertEqual(config['default_agent'], 'orchestrator')
        self.assertEqual(config['plugins'][0], 'other')
        self.assertEqual(config['plugins'][1], {'package': str(self.home/'orchestrator-kit/v1/plugin'), 'options': {'models': {
            'TIER_ROUTER': 'axurion/astra-coding', 'TIER_FAST': 'axurion/astra-coding',
            'TIER_REASONING': 'axurion/astra-coding', 'TIER_CODE': 'axurion/astra-coding', 'TIER_REVIEW': 'axurion/astra-coding'}}})
        cli.orchestrator_kit.install.assert_called_with(self.home/'orchestrator-kit')

    def test_legacy_model_overrides_with_and_without_orchestrator(self):
        for args in [(), ('--no-orchestrator',)]:
            with self.subTest(args=args):
                os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({
                    'model': 'other/model', 'providers': {'axurion': {'models': {
                        'astra-coding': {'body': {'reasoning_effort': 'low', 'other': True}}
                    }}}})
                _, env, _ = self.run_cli(*args)
                config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
                self.assertEqual(config['model'], 'axurion/astra-coding')
                self.assertEqual(config['providers']['axurion']['models']['astra-coding']['body'],
                                 {'reasoning_effort': 'high', 'other': True})

    def test_non_object_inline_is_preserved_without_crashing(self):
        for content in ['[]', 'null', '42', '"text"']:
            for args in [(), ('--no-orchestrator',), ('continue',)]:
                with self.subTest(content=content, args=args):
                    os.environ['OPENCODE_CONFIG_CONTENT'] = content
                    cli.orchestrator_kit.install.reset_mock()
                    _, env, warning = self.run_cli(*args)
                    self.assertEqual(env['OPENCODE_CONFIG_CONTENT'], content)
                    self.assertIn('inválido', warning)
                    cli.orchestrator_kit.install.assert_not_called()

    def test_unresolved_plugin_identity_skips_automatic_orchestrator(self):
        os.environ['PRIVATE_PLUGIN_NAME'] = 'secret-plugin-value'
        entries = ('{env:PRIVATE_PLUGIN_NAME}', 'prefix-{file:/private/plugin-id}',
                   {'package': '{env:PRIVATE_PLUGIN_NAME}', 'options': {'keep': True}},
                   ['prefix-{file:/private/plugin-id}', {'keep': True}])
        for source in ('inline', 'file'):
            for key in ('plugin', 'plugins'):
                for entry in entries:
                    with self.subTest(source=source, key=key, entry=entry):
                        original = {key: [entry], 'custom': {'keep': True}}
                        content = json.dumps(original)
                        path = self.home/'opencode.jsonc'
                        if source == 'inline':
                            os.environ['OPENCODE_CONFIG_CONTENT'] = content
                            path.unlink(missing_ok=True)
                        else:
                            os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({'custom_inline': True})
                            path.write_text(content)
                        cli.orchestrator_kit.install.reset_mock()
                        command, env, warning = self.run_cli('opencode', str(self.home))
                        self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', str(self.home)])
                        self.assertIn('Orchestrator indisponível', warning)
                        self.assertNotIn('PRIVATE_PLUGIN_NAME', warning)
                        self.assertNotIn('/private/plugin-id', warning)
                        self.assertNotIn('secret-plugin-value', warning)
                        inline = json.loads(env['OPENCODE_CONFIG_CONTENT'])
                        self.assertNotIn('default_agent', inline)
                        if source == 'inline':
                            self.assertEqual(inline[key], original[key])
                            self.assertEqual(inline['custom'], original['custom'])
                        else:
                            self.assertEqual(path.read_text(), content)
                            self.assertNotIn('plugins', inline)
                            self.assertTrue(inline['custom_inline'])
                        cli.orchestrator_kit.install.assert_not_called()

    def test_dynamic_top_level_key_skips_automatic_orchestrator(self):
        os.environ['PRIVATE_FIELD'] = 'plugins'
        os.environ['PRIVATE_SUFFIX'] = 'ins'
        for source in ('inline', 'file'):
            for key in ('{env:PRIVATE_FIELD}', 'plug{env:PRIVATE_SUFFIX}', '{file:/private/field-name}', 'plug{file:/private/field-name}'):
                with self.subTest(source=source, key=key):
                    original = {key: ['other'], 'custom': {'keep': True}}
                    content = json.dumps(original)
                    path = self.home/'opencode.jsonc'
                    if source == 'inline':
                        os.environ['OPENCODE_CONFIG_CONTENT'] = content
                        path.unlink(missing_ok=True)
                    else:
                        os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({'custom_inline': True})
                        path.write_text(content)
                    cli.orchestrator_kit.install.reset_mock()
                    command, env, warning = self.run_cli('opencode', str(self.home))
                    self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', str(self.home)])
                    self.assertIn('Orchestrator indisponível', warning)
                    self.assertNotIn('PRIVATE_FIELD', warning)
                    self.assertNotIn('PRIVATE_SUFFIX', warning)
                    self.assertNotIn('/private/field-name', warning)
                    self.assertNotIn('plugins', warning)
                    inline = json.loads(env['OPENCODE_CONFIG_CONTENT'])
                    self.assertNotIn('default_agent', inline)
                    self.assertNotIn('plugins', inline)
                    if source == 'inline':
                        self.assertEqual(inline[key], original[key])
                        self.assertEqual(inline['custom'], original['custom'])
                    else:
                        self.assertEqual(path.read_text(), content)
                        self.assertTrue(inline['custom_inline'])
                    cli.orchestrator_kit.install.assert_not_called()

    def test_dynamic_plugin_object_key_skips_automatic_orchestrator(self):
        os.environ['PRIVATE_FIELD'] = 'package'
        os.environ['PRIVATE_SUFFIX'] = 'age'
        for source in ('inline', 'file'):
            for section in ('plugin', 'plugins'):
                for key in ('{env:PRIVATE_FIELD}', 'pack{env:PRIVATE_SUFFIX}', '{file:/private/plugin-field}'):
                    with self.subTest(source=source, section=section, key=key):
                        original = {section: [{key: 'existing-orchestrator', 'options': {'keep': True}}]}
                        content = json.dumps(original)
                        path = self.home/'opencode.jsonc'
                        if source == 'inline':
                            os.environ['OPENCODE_CONFIG_CONTENT'] = content
                            path.unlink(missing_ok=True)
                        else:
                            os.environ['OPENCODE_CONFIG_CONTENT'] = '{}'
                            path.write_text(content)
                        cli.orchestrator_kit.install.reset_mock()
                        command, env, warning = self.run_cli('opencode', str(self.home))
                        self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', str(self.home)])
                        self.assertIn('Orchestrator indisponível', warning)
                        for secret in ('PRIVATE_FIELD', 'PRIVATE_SUFFIX', '/private/plugin-field', 'existing-orchestrator'):
                            self.assertNotIn(secret, warning)
                        inline = json.loads(env['OPENCODE_CONFIG_CONTENT'])
                        self.assertNotIn('default_agent', inline)
                        if source == 'inline':
                            self.assertEqual(inline[section], original[section])
                        else:
                            self.assertEqual(path.read_text(), content)
                            self.assertNotIn('plugins', inline)
                        cli.orchestrator_kit.install.assert_not_called()

    def test_duplicate_config_key_does_not_leak_in_warning(self):
        content = '{"{env:PRIVATE_DUPLICATE}": 1, "{env:PRIVATE_DUPLICATE}": 2}'
        for source in ('inline', 'file'):
            with self.subTest(source=source):
                path = self.home/'opencode.jsonc'
                if source == 'inline':
                    os.environ['OPENCODE_CONFIG_CONTENT'] = content
                    path.unlink(missing_ok=True)
                else:
                    os.environ['OPENCODE_CONFIG_CONTENT'] = '{}'
                    path.write_text(content)
                cli.orchestrator_kit.install.reset_mock()
                command, env, warning = self.run_cli('opencode', str(self.home))
                self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', str(self.home)])
                self.assertIn('Orchestrator', warning)
                self.assertNotIn('PRIVATE_DUPLICATE', warning)
                if source == 'inline':
                    self.assertEqual(env['OPENCODE_CONFIG_CONTENT'], content)
                else:
                    self.assertEqual(path.read_text(), content)
                    self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
                cli.orchestrator_kit.install.assert_not_called()

    def test_reference_in_plugin_options_does_not_hide_plugin_identity(self):
        os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps({'plugins': [
            {'package': 'unrelated-plugin', 'options': {'token': '{env:SECRET_TOKEN}', '{env:OPTION_KEY}': 'value'}}
        ]})
        _, env, warning = self.run_cli('opencode', str(self.home))
        config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        self.assertNotIn('Orchestrator indisponível', warning)
        self.assertEqual(config['plugins'][0]['options']['token'], '{env:SECRET_TOKEN}')
        self.assertEqual(config['plugins'][0]['options']['{env:OPTION_KEY}'], 'value')
        self.assertEqual(config['plugins'][1]['package'], str(self.home/'orchestrator-kit/v1/plugin'))

    def test_positional_directory_config_not_cwd(self):
        cwd = self.home/'cwd'
        target = self.home/'project'/'subdir'
        cwd.mkdir()
        target.mkdir(parents=True)
        (cwd/'opencode.json').write_text('{"plugins":["cwd-orchestrator"]}')
        config_file = target.parent/'opencode.jsonc'
        config_file.write_text('{"default_agent":"chosen", "plugins":["other"]}')
        old = Path.cwd()
        try:
            os.chdir(cwd)
            command, env, warning = self.run_cli('opencode', str(target))
            self.assertEqual(command[-1], str(target))
            config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
            self.assertNotIn('default_agent', config)
            self.assertIn('plugins', config)
            self.assertNotIn('indisponível', warning)
            config_file.write_text('{"plugins":[{"package":"project-orchestrator", "options":{"models":{"TIER_CODE":"mine"}}}]}')
            cli.orchestrator_kit.install.reset_mock()
            _, env, warning = self.run_cli('opencode', str(target))
            self.assertIn('já configurado', warning)
            self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
            cli.orchestrator_kit.install.assert_not_called()
        finally:
            os.chdir(old)

    def test_missing_model_or_offline_skips_automatic_plugin_with_warning(self):
        for response in [cli.CLIError('offline'), ({'data': [{'id': 'another-model'}]}, 1)]:
            with self.subTest(response=response), patch.object(cli, 'request', side_effect=response if isinstance(response, Exception) else None, return_value=response):
                cli.orchestrator_kit.install.reset_mock()
                _, env, warning = self.run_cli('opencode')
                self.assertIn('Orchestrator indisponível', warning)
                self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
                cli.orchestrator_kit.install.assert_not_called()

    def test_xdg_config_does_not_resolve_home(self):
        overlay = self.home/'child-xdg/opencode/project/project-id'
        overlay.mkdir(parents=True)
        (overlay/'opencode.json').write_text('{"default_agent":"personal-agent"}')
        env = {'XDG_CONFIG_HOME': str(self.home/'child-xdg')}
        overrides = {}
        with patch.object(Path, 'home', side_effect=RuntimeError('home unavailable')):
            cli.orchestrator_config(self.home, env, overrides, False, self.home, 'astra-coding')
        self.assertNotIn('default_agent', overrides)
        self.assertIn('plugins', overrides)

    def test_personal_project_overlays_preserve_choices_and_plugin_options(self):
        overlay = self.home/'xdg/opencode/project/project-id'
        overlay.mkdir(parents=True)
        file = overlay/'opencode.jsonc'
        file.write_text('{"default_agent":"personal-agent"}')
        _, env, _ = self.run_cli('opencode')
        config = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        self.assertNotIn('default_agent', config)
        self.assertIn('plugins', config)
        file.write_text('{"plugins":[{"package":"personal-orchestrator", "options":{"models":{"TIER_CODE":"mine"}}}]}')
        cli.orchestrator_kit.install.reset_mock()
        _, env, warning = self.run_cli('opencode')
        self.assertIn('já configurado', warning)
        self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        self.assertIn('mine', file.read_text())
        cli.orchestrator_kit.install.assert_not_called()

    def test_run_and_mini_remain_native_commands(self):
        for args in [('run',), ('run', 'prompt'), ('run', '--agent', 'review', 'prompt'),
                     ('run', '--continue', 'prompt'), ('mini',), ('mini', '--session', 'abc')]:
            with self.subTest(args=args):
                cli.orchestrator_kit.install.reset_mock()
                command, env, warning = self.run_cli('opencode', '--', *args)
                self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', *args])
                self.assertIn('subcomando OpenCode', warning)
                self.assertNotIn('plugins', json.loads(env.get('OPENCODE_CONFIG_CONTENT', '{}')))
                cli.orchestrator_kit.install.assert_not_called()

    def test_native_commands_skip_catalogue_and_kit(self):
        for name in ('serve', 'models', 'stats', 'web', 'attach', 'agent', 'session', 'run', 'mini'):
            with self.subTest(name=name):
                cli.request.reset_mock()
                cli.orchestrator_kit.install.reset_mock()
                command, _, _ = self.run_cli('opencode', '--', name)
                self.assertEqual(command[-1], name)
                if name in ('run', 'mini'):
                    self.assertIn('--standalone', command)
                else:
                    self.assertNotIn('--standalone', command)
                cli.request.assert_not_called()
                cli.orchestrator_kit.install.assert_not_called()

    def test_run_yolo_after_format_is_translated_with_warning(self):
        command, _, warning = self.run_cli('opencode', 'run', '--format', 'json', '--yolo', 'hello')
        self.assertIn('--standalone', command)
        self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', 'run', '--auto', '--format', 'json', 'hello'])
        self.assertNotIn('--yolo', command)
        self.assertIn('YOLO ativo', warning)

    def test_run_mini_server_positions_and_option_values(self):
        for name in ('run', 'mini'):
            for args in ([name, '--server', 'http://localhost:4096'],
                         [name, '--server=http://localhost:4096']):
                with self.subTest(args=args):
                    command, _, _ = self.run_cli('opencode', '--', *args)
                    self.assertNotIn('--standalone', command)
            command, _, warning = self.run_cli('opencode', '--', name, '--agent', '--server')
            self.assertNotIn('--standalone', command)
            self.assertIn('credencial', warning)
        command, _, _ = self.run_cli('opencode', '--', 'run', '--format', 'json', '--', '--server')
        self.assertIn('--standalone', command)

    def test_global_yolo_before_passthrough_run_uses_run_flag(self):
        command, _, warning = self.run_cli('--yolo', 'opencode', '--', 'run', '--format', 'json', 'hello')
        self.assertEqual(command, ['/bin/axurion-opencode', '--standalone', 'run', '--auto', '--format', 'json', 'hello'])
        self.assertIn('YOLO ativo', warning)

    def test_run_yolo_does_not_duplicate_native_auto(self):
        command, _, _ = self.run_cli('opencode', 'run', '--auto', '--yolo', 'hello')
        self.assertEqual(command.count('--auto'), 1)

    def test_run_separator_preserves_native_prompt(self):
        command, _, warning = self.run_cli('opencode', 'run', '--format', 'json', '--', '--yolo')
        self.assertEqual(command[-2:], ['--', '--yolo'])
        self.assertNotIn('--auto', command)
        self.assertNotIn('YOLO ativo', warning)

    def test_run_unknown_arity_with_yolo_fails_before_launch(self):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), 'opencode', 'run', '--unknown', '--yolo', 'hello'])
        self.assertEqual(result, 1)
        self.assertIn('--yolo', err.getvalue())
        cli.subprocess.call.assert_not_called()

    def test_mini_wrapper_yolo_fails_before_launch(self):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), 'opencode', 'mini', '--yolo'])
        self.assertEqual(result, 1)
        self.assertIn('--yolo', err.getvalue())
        cli.subprocess.call.assert_not_called()

    def test_run_separator_after_missing_flag_value_preserves_native_prompt(self):
        command, _, warning = self.run_cli('opencode', 'run', '--file', '--', '--yolo', 'hello')
        self.assertNotIn('--auto', command)
        self.assertEqual(command[-4:], ['--file', '--', '--yolo', 'hello'])
        self.assertNotIn('YOLO ativo', warning)

    def test_global_yolo_mini_after_separator_is_rejected(self):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), '--yolo', 'opencode', '--', 'mini'])
        self.assertEqual(result, 1)
        self.assertIn('--yolo', err.getvalue())
        cli.subprocess.call.assert_not_called()

    def test_explicit_native_yolo_warns_but_values_and_separator_do_not(self):
        command, _, warning = self.run_cli('opencode', '--', 'run', '--format', 'json', '--yolo', 'hello')
        self.assertIn('--yolo', command)
        self.assertIn('YOLO ativo', warning)
        _, _, warning = self.run_cli('opencode', '--', 'run', '--file=--yolo', 'hello')
        self.assertNotIn('YOLO ativo', warning)
        _, _, warning = self.run_cli('opencode', '--', 'run', '--', '--yolo')
        self.assertNotIn('YOLO ativo', warning)

    def test_global_yolo_rejects_ambiguous_subcommand(self):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), '--yolo', 'opencode', '--', '--unknown', 'run', 'hello'])
        self.assertEqual(result, 1)
        self.assertIn('--yolo', err.getvalue())
        cli.subprocess.call.assert_not_called()

    def test_unknown_option_value_named_run_is_ambiguous(self):
        cli.subprocess.call.reset_mock()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = cli.main(['--home', str(self.home), 'opencode', '--', '--unknown', 'run'])
        self.assertEqual(result, 1)
        cli.subprocess.call.assert_not_called()

    def test_run_format_attached_value_is_not_yolo_flag(self):
        command, _, warning = self.run_cli('opencode', 'run', '--format=--yolo', 'hello')
        self.assertEqual(command[-3:], ['run', '--format=--yolo', 'hello'])
        self.assertNotIn('--auto', command)
        self.assertNotIn('YOLO ativo', warning)

    def test_known_native_options_allow_orchestrator(self):
        for native in (['--port', '4096'], ['--hostname=localhost'], ['--fork'], ['-m', 'axurion/model'], ['--title', 'test']):
            with self.subTest(native=native):
                cli.orchestrator_kit.install.reset_mock()
                self.run_cli('opencode', '--', *native)
                cli.orchestrator_kit.install.assert_called_once()

    def test_server_after_passthrough_separator_is_positional(self):
        command, _, _ = self.run_cli('opencode', '--', '--', '--server')
        self.assertIn('--standalone', command)
        self.assertEqual(command[-2:], ['--', '--server'])

    def test_server_excludes_standalone_but_not_when_value(self):
        for native in (['--server', 'http://localhost:4096'], ['--server=http://localhost:4096']):
            with self.subTest(native=native):
                command, _, _ = self.run_cli('opencode', '--', *native)
                self.assertNotIn('--standalone', command)
        command, _, _ = self.run_cli('opencode', '--', '--prompt=--server')
        self.assertIn('--standalone', command)

    def test_unknown_positional_and_options_skip_catalogue(self):
        for native in (['unknown-command'], ['--unknown', str(self.home)], ['--', 'serve']):
            with self.subTest(native=native):
                cli.request.reset_mock()
                cli.orchestrator_kit.install.reset_mock()
                self.run_cli('opencode', '--', *native)
                cli.request.assert_not_called()
                cli.orchestrator_kit.install.assert_not_called()

    def test_unknown_option_skips_orchestrator_instead_of_guessing_directory(self):
        _, env, warning = self.run_cli('opencode', '--', '--unknown', str(self.home))
        self.assertIn('diretório não identificado', warning)
        self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        cli.orchestrator_kit.install.assert_not_called()

    def test_resume_keeps_session_selection(self):
        for args in [('continue',), ('resume', 'abc'), ('opencode', 'continue'), ('opencode', '--', '--session', 'abc')]:
            with self.subTest(args=args):
                cli.request.reset_mock()
                cli.orchestrator_kit.install.reset_mock()
                _, env, _ = self.run_cli(*args)
                config = json.loads(env.get('OPENCODE_CONFIG_CONTENT', '{}'))
                self.assertIn('plugins', config)
                self.assertNotIn('default_agent', config)
                self.assertNotIn('model', config)
                cli.request.assert_called_once_with(self.config, 'secret', '/models')
                cli.orchestrator_kit.install.assert_called_once()

    def test_resume_offline_warns_and_preserves_session_selection(self):
        with patch.object(cli, 'request', side_effect=cli.CLIError('offline')):
            _, env, warning = self.run_cli('resume', 'abc')
            self.assertIn('Orchestrator indisponível', warning)
            self.assertIn('offline', warning)
            self.assertNotIn('OPENCODE_CONFIG_CONTENT', env)
            cli.orchestrator_kit.install.assert_not_called()

    def test_explicit_agent_is_preserved(self):
        os.environ['OPENCODE_CONFIG_CONTENT'] = '{"default_agent":"my-agent"}'
        _, env, _ = self.run_cli()
        self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['default_agent'], 'my-agent')
        del os.environ['OPENCODE_CONFIG_CONTENT']
        directory = self.home/'xdg/opencode'
        directory.mkdir(parents=True)
        (directory/'opencode.jsonc').write_text('{ // choice\n "default_agent": "my-agent", }')
        _, env, _ = self.run_cli()
        self.assertNotIn('default_agent', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        _, env, _ = self.run_cli('opencode', '--agent', 'build')
        self.assertNotIn('default_agent', json.loads(env['OPENCODE_CONFIG_CONTENT']))

    def test_opt_out_positions(self):
        for args in [('--no-orchestrator',), ('opencode', '--no-orchestrator'), ('opencode', 'continue', '--no-orchestrator'), ('continue', '--no-orchestrator'), ('resume', 'abc', '--no-orchestrator')]:
            with self.subTest(args=args):
                cli.orchestrator_kit.install.reset_mock()
                cli.request.reset_mock()
                command, env, _ = self.run_cli(*args)
                cli.request.assert_not_called()
                self.assertNotIn('--no-orchestrator', command)
                self.assertNotIn('plugins', json.loads(env.get('OPENCODE_CONFIG_CONTENT', '{}')))
                cli.orchestrator_kit.install.assert_not_called()

    def test_original_and_other_harness_are_isolated(self):
        with patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/opencode'):
            _, env, _ = self.run_cli('opencode')
            self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        with patch.object(cli.HARNESSES['pi'], 'detect', return_value='/bin/pi'), patch.object(cli.HARNESSES['pi'], 'configured', return_value=True):
            _, env, _ = self.run_cli('--no-orchestrator', 'pi')
            self.assertNotIn('OPENCODE_CONFIG_CONTENT', env)
        cli.orchestrator_kit.install.assert_not_called()

    def test_legacy_plugin_conflicts_in_inline_and_project_files(self):
        target = self.home/'project'
        target.mkdir()
        config_file = target/'opencode.jsonc'
        for entry in ['legacy-orchestrator', ['legacy-orchestrator', {'models': {'TIER_CODE': 'mine'}}]]:
            for source in ('inline', 'file'):
                with self.subTest(entry=entry, source=source):
                    value = json.dumps({'plugin': [entry]})
                    if source == 'inline':
                        os.environ['OPENCODE_CONFIG_CONTENT'] = value
                    else:
                        os.environ.pop('OPENCODE_CONFIG_CONTENT', None)
                        config_file.write_text(value)
                    cli.orchestrator_kit.install.reset_mock()
                    _, env, warning = self.run_cli('opencode', str(target))
                    self.assertIn('já configurado', warning)
                    self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
                    if source == 'inline':
                        self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['plugin'], [entry])
                    else:
                        self.assertEqual(config_file.read_text(), value)
                    cli.orchestrator_kit.install.assert_not_called()
                    if source == 'file': config_file.unlink()
        os.environ.pop('OPENCODE_CONFIG_CONTENT', None)

    def test_failure_and_conflict_warn_and_launch(self):
        with patch.object(cli.orchestrator_kit, 'install', side_effect=cli.orchestrator_kit.InstallError('unavailable')):
            _, env, warning = self.run_cli()
            self.assertIn('lançamento legado', warning)
            self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        os.environ['OPENCODE_CONFIG_CONTENT'] = '{"plugins":[{"package":"my-orchestrator", "options":{"models":{"TIER_CODE":"mine"}}}]}'
        _, env, warning = self.run_cli()
        self.assertIn('já configurado', warning)
        self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['plugins'][0]['options']['models']['TIER_CODE'], 'mine')
        del os.environ['OPENCODE_CONFIG_CONTENT']
        directory = self.home/'xdg/opencode'
        directory.mkdir(parents=True)
        (directory/'opencode.json').write_text('{"plugins":[{"package":"orchestrator-kit", "options":{"models":{"TIER_CODE":"mine"}}}]}')
        cli.orchestrator_kit.install.reset_mock()
        _, env, warning = self.run_cli()
        self.assertIn('já configurado', warning)
        self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
        cli.orchestrator_kit.install.assert_not_called()
        os.environ['OPENCODE_CONFIG_CONTENT'] = '{bad'
        _, env, warning = self.run_cli()
        self.assertEqual(env['OPENCODE_CONFIG_CONTENT'], '{bad')
        self.assertIn('inválido', warning)
