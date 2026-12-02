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
                self.assertNotIn('plugins', json.loads(env['OPENCODE_CONFIG_CONTENT']))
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
