import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli, opencode_auth


class NativeAuthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'axurion'
        self.config = dict(storage='file', base_url='https://example.test/v1',
                           model='astra-coding', effort='medium')
        self.entries = {}
        self.fail_import = False
        for p in (patch.dict(os.environ, XDG_CONFIG_HOME=temp.name, AXURION_API_KEY='',
                             AXURION_NO_UPDATE_CHECK='1', OPENCODE_SERVER_URL='https://example.invalid'),
                  patch.object(cli, 'detect_opencode', return_value='opencode'),
                  patch.object(cli.HARNESSES['opencode'], 'version', return_value=(2,6,5)),
                  patch.object(cli, 'request', return_value=({'data':[{'id':'astra-coding'}]}, 1)),
                  patch.object(cli, 'secret_prompt', return_value='new-test-key'),
                  patch('subprocess.run', side_effect=self.command)):
            p.start()
            self.addCleanup(p.stop)
        cli.save_config(self.home, self.config)
        cli.store_key(self.home, 'file', 'first-test-key')

    def command(self, args, **kwargs):
        self.assertEqual(args[:2], ['opencode', 'auth'])
        self.assertEqual(args[-1], '--standalone')
        self.assertEqual(kwargs['cwd'], self.home)
        self.assertNotIn('test-key', str(args))
        self.assertNotIn('AXURION_API_KEY', kwargs['env'])
        self.assertNotIn('OPENCODE_SERVER_URL', kwargs['env'])
        output = ''
        if args[2] == 'list':
            output = json.dumps([{'id':'other', 'connections':[{'type':'credential','id':'other'}]},
                                 {'id':'axurion','connections':[
                                     {'id':i, 'type':'credential','label':entry['label']}
                                     for i,entry in self.entries.items()]}])
        elif args[2] == 'import':
            if self.fail_import:
                return subprocess.CompletedProcess(args, 1, '', kwargs['input'])
            item, = json.loads(kwargs['input'])
            self.assertEqual(item['integrationID'], 'axurion')
            self.assertTrue(item['active'])
            self.assertEqual(item['value']['type'], 'key')
            self.entries.setdefault(item['id'], item)
        else:
            self.assertEqual(args[2:4], ['logout','axurion'])
            del self.entries[args[4]]
        return subprocess.CompletedProcess(args, 0, output, '')

    def invoke(self, *args):
        return cli.main(['--home', str(self.home), *args])

    def test_sync_rotate_logout(self):
        for command, key in [(('sync','opencode'), 'first-test-key'), (('login',), 'new-test-key')]:
            self.assertEqual(self.invoke(*command), 0)
            item, = self.entries.values()
            self.assertEqual(item['value']['key'], key)
            for path in (opencode_auth._receipt(self.home), cli.HARNESSES['opencode'].path()):
                self.assertNotIn('test-key', path.read_text(encoding='utf-8'))
        self.assertEqual(self.invoke('logout'), 0)
        self.assertFalse(self.entries)
        self.assertFalse((self.home/'gateway.key').exists())

    def test_uninstall_preserves_manual_accounts_and_cli_key(self):
        self.assertEqual(self.invoke('sync','opencode'), 0)
        self.entries['manual'] = {'label':'Axurion CLI'}
        self.assertEqual(self.invoke('uninstall','opencode'), 0)
        self.assertEqual(list(self.entries), ['manual'])
        self.assertEqual(cli.get_key(self.home, self.config), 'first-test-key')

    def test_unmanaged_account_never_replaced(self):
        self.entries['manual'] = {'label':'My account'}
        self.assertEqual(self.invoke('sync','opencode'), 1)
        self.assertEqual(list(self.entries), ['manual'])

    def test_environment_override_and_legacy_versions_are_not_imported(self):
        with patch.dict(os.environ, AXURION_API_KEY='temporary-test-key'):
            self.assertEqual(self.invoke('sync','opencode'), 0)
        opencode_auth.sync(self.home, 'opencode', (1,19,5), 'first-test-key', cli.atomic)
        self.assertFalse(self.entries)

    def test_failed_rotation_preserves_previous_key_and_redacts_output(self):
        import io
        self.assertEqual(self.invoke('sync','opencode'), 0)
        self.fail_import = True
        with patch('sys.stderr', new_callable=io.StringIO) as err:
            self.assertEqual(self.invoke('login'), 1)
            self.assertNotIn('new-test-key', err.getvalue())
        self.assertEqual(cli.get_key(self.home, self.config), 'first-test-key')
        item, = self.entries.values()
        self.assertEqual(item['value']['key'], 'first-test-key')
        self.assertEqual(self.invoke('logout'), 0)
        self.assertFalse(self.entries)
