import hashlib
import io
import json
from email.message import Message
import os
import urllib.request
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from gateway_cli import cli, updater


def archive(version):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:
        z.writestr(zipfile.ZipInfo('__main__.py'), '')
        z.writestr(zipfile.ZipInfo('gateway_cli/cli.py'), '')
        z.writestr(zipfile.ZipInfo('gateway_cli/__init__.py'), f"__version__ = '{version}'")
    return b.getvalue()

def release(tag, pre=False):
    return {'tag_name':tag,'prerelease':pre,'draft':False,'assets':[{'name':n,'browser_download_url':'https://example.invalid'} for n in ('gateway-cli.pyz','gateway-cli.pyz.sha256')]}

class FetchTests(unittest.TestCase):
    def fetch_with_responses(self, url, responses, limit=100):
        requests = []

        class FakeHTTPS(urllib.request.HTTPSHandler):
            def https_open(self, request):
                requests.append(request.full_url)
                status, location, body = responses[request.full_url]
                headers = Message()
                if location is not None: headers['Location'] = location
                response = urllib.request.addinfourl(io.BytesIO(body), headers, request.full_url, status)
                response.msg = 'Found' if status == 302 else 'OK'
                return response

        class FakeHTTP(urllib.request.HTTPHandler):
            def http_open(self, request):
                requests.append(request.full_url)
                raise AssertionError('HTTP request must not be sent')

        build = urllib.request.build_opener
        opener = build(FakeHTTPS(), FakeHTTP())
        with patch.object(urllib.request, '_opener', opener), patch.object(urllib.request, 'build_opener', side_effect=lambda *handlers: build(*handlers, FakeHTTPS(), FakeHTTP())):
            try:
                return updater.fetch(url, limit), requests
            finally:
                self.requests = requests

    def test_rejects_non_https_origin_before_request(self):
        for url in ('http://example.test/start', 'file:///local/file'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.fetch_with_responses(url, {})
            self.assertEqual(self.requests, [])

    def test_rejects_https_to_http_redirect_before_request(self):
        with self.assertRaises(ValueError):
            self.fetch_with_responses('https://example.test/start', {
                'https://example.test/start': (302, 'http://example.test/unsafe', b''),
            })
        self.assertEqual(self.requests, ['https://example.test/start'])

    def test_follows_https_redirect_and_preserves_limit(self):
        responses = {
            'https://example.test/start': (302, 'https://cdn.example.test/package', b''),
            'https://cdn.example.test/package': (200, None, b'abcd'),
        }
        data, requests = self.fetch_with_responses('https://example.test/start', responses, 4)
        self.assertEqual(data, b'abcd')
        self.assertEqual(requests, ['https://example.test/start', 'https://cdn.example.test/package'])
        with self.assertRaises(ValueError):
            self.fetch_with_responses('https://example.test/start', responses, 3)


class UpdaterTests(unittest.TestCase):
    def test_archive_fixture_is_independent_of_clock(self):
        with patch('zipfile.time.localtime', return_value=(2024, 1, 1, 0, 0, 0, 0, 1, -1)):
            first = archive('1.2.0')
        with patch('zipfile.time.localtime', return_value=(2025, 2, 2, 1, 2, 4, 6, 33, -1)):
            second = archive('1.2.0')
        self.assertEqual(first, second)
        with zipfile.ZipFile(io.BytesIO(first)) as z:
            self.assertEqual(z.read('gateway_cli/__init__.py'), b"__version__ = '1.2.0'")

    def test_selection_and_versions(self):
        rows=[release('v1.2.0'),release('v1.3.0-beta.2',True),release('v1.3.0-beta.10',True)]
        self.assertEqual(updater.select_release(rows,'stable')['tag_name'],'v1.2.0')
        self.assertEqual(updater.select_release(rows,'beta')['tag_name'],'v1.3.0-beta.10')
        self.assertEqual(updater.select_release(rows,'stable','v1.3.0-beta.2')['tag_name'],'v1.3.0-beta.2')
        self.assertGreater(updater.version_key('1.3.0'),updater.version_key('1.3.0-beta.10'))
    def test_beta_selects_newer_stable_and_prefers_newer_beta(self):
        rows = [release('v1.2.0-beta.14', True), release('v1.2.0'), release('v1.1.9')]
        self.assertEqual(updater.select_release(rows, 'beta')['tag_name'], 'v1.2.0')
        rows.append(release('v1.3.0-beta.1', True))
        self.assertEqual(updater.select_release(rows, 'beta')['tag_name'], 'v1.3.0-beta.1')
        self.assertEqual(updater.select_release(rows, 'stable')['tag_name'], 'v1.2.0')

    def test_automatic_selection_rejects_inconsistent_release_metadata(self):
        valid = [release('v1.2.0'), release('v1.3.0-beta.1', True)]
        invalid = [release('v3.0.0', True), release('v4.0.0-beta.1'), {**release('v5.0.0'), 'prerelease': None}]
        for item in invalid:
            with self.subTest(tag=item['tag_name']):
                self.assertEqual(updater.select_release(valid + [item], 'beta')['tag_name'], 'v1.3.0-beta.1')
                self.assertEqual(updater.select_release(valid + [item], 'stable')['tag_name'], 'v1.2.0')
                with self.assertRaises(ValueError):
                    updater.select_release([item], 'beta')
                self.assertEqual(updater.select_release([item], 'beta', item['tag_name']), item)

    def test_background_worker_ignores_inconsistent_releases_in_beta_channel(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / 'update.json').write_text(json.dumps({'channel': 'beta', 'auto_check': True}))
            rows = [release('v1.2.0'), release('v1.3.0-beta.1', True), release('v3.0.0', True), release('v4.0.0-beta.1')]
            with patch.object(updater, 'releases', return_value=rows):
                updater.background_worker(home, '1.2.0-beta.1', cli.atomic)
            self.assertEqual(json.loads((home / 'update.json').read_text()), {'channel': 'beta', 'auto_check': True, 'available': 'v1.3.0-beta.1'})

    def test_beta_update_installs_stable_without_automatic_downgrade(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / 'home'
            home.mkdir()
            current = archive('1.2.0-beta.14')
            target = home / 'gateway-cli.pyz'
            target.write_bytes(current)
            stable = archive('1.2.0')
            with patch.object(cli, '__version__', '1.2.0-beta.14'), patch.object(cli, 'launcher_bin', return_value=Path(d) / 'bin'), patch.object(updater, 'releases', return_value=[release('v1.1.9'), release('v1.2.0-beta.14', True), release('v1.2.0')]), patch.object(updater, 'package', return_value=stable):
                self.assertEqual(cli.main(['--home', str(home), 'update']), 0)
            self.assertEqual(target.read_bytes(), stable)
            self.assertEqual(json.loads((home / 'update.json').read_text())['channel'], 'stable')
            target.write_bytes(current)
            (home / 'update.json').unlink()
            with patch.object(cli, '__version__', '1.2.0-beta.14'), patch.object(updater, 'releases', return_value=[release('v1.1.9')]), patch.object(updater, 'package') as package:
                self.assertEqual(cli.main(['--home', str(home), 'update']), 0)
                package.assert_not_called()
            self.assertEqual(target.read_bytes(), current)

    def test_explicit_beta_installs_latest_prerelease_not_newer_stable(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / 'home'
            home.mkdir()
            target = home / 'gateway-cli.pyz'
            target.write_bytes(archive('1.0.0'))
            beta = archive('1.3.0-beta.2')
            rows = [release('v2.0.0'), release('v1.3.0-beta.1', True), release('v1.3.0-beta.2', True), release('v3.0.0', True), release('v4.0.0-beta.1')]
            with patch.object(cli, '__version__', '1.0.0'), patch.object(cli, 'launcher_bin', return_value=Path(d) / 'bin'), patch.object(updater, 'releases', return_value=rows), patch.object(updater, 'package', side_effect=lambda item: archive(item['tag_name'][1:])):
                self.assertEqual(cli.main(['--home', str(home), 'update', '--beta']), 0)
            self.assertEqual(target.read_bytes(), beta)
            self.assertEqual(json.loads((home / 'update.json').read_text())['channel'], 'beta')

    def test_explicit_beta_without_valid_prerelease_does_not_install_stable(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            current = archive('1.0.0')
            (home / 'gateway-cli.pyz').write_bytes(current)
            rows = [release('v2.0.0'), release('v3.0.0', True), release('v4.0.0-beta.1')]
            with patch.object(cli, '__version__', '1.0.0'), patch.object(cli, 'launcher_bin', return_value=home / 'bin'), patch.object(updater, 'releases', return_value=rows), patch.object(updater, 'package', side_effect=lambda item: archive(item['tag_name'][1:])) as package:
                self.assertEqual(cli.main(['--home', str(home), 'update', '--beta']), 1)
                package.assert_not_called()
            self.assertEqual((home / 'gateway-cli.pyz').read_bytes(), current)

    def test_explicit_beta_does_not_downgrade_and_version_can_select_older_tag(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / 'home'
            home.mkdir()
            target = home / 'gateway-cli.pyz'
            current = archive('2.0.0')
            target.write_bytes(current)
            rows = [release('v1.3.0-beta.1', True), release('v1.2.0')]
            with patch.object(cli, '__version__', '2.0.0'), patch.object(cli, 'launcher_bin', return_value=Path(d) / 'bin'), patch.object(updater, 'releases', return_value=rows), patch.object(updater, 'package', side_effect=lambda item: archive(item['tag_name'][1:])) as package:
                self.assertEqual(cli.main(['--home', str(home), 'update', '--beta']), 0)
                package.assert_not_called()
                self.assertEqual(target.read_bytes(), current)
                self.assertEqual(cli.main(['--home', str(home), 'update', '--version', 'v1.3.0-beta.1']), 0)
            self.assertEqual(target.read_bytes(), archive('1.3.0-beta.1'))

    def test_checksum(self):
        data=archive('1.3.0')
        with patch.object(updater,'fetch',side_effect=[data,hashlib.sha256(data).hexdigest().encode()]): self.assertEqual(updater.package(release('v1.3.0')),data)
        with patch.object(updater,'fetch',side_effect=[data,b'0'*64]):
            with self.assertRaises(ValueError): updater.package(release('v1.3.0'))
    def test_install_and_rollback_preserve_config(self):
        with tempfile.TemporaryDirectory() as d:
            old=archive('1.2.0-beta.3')
            home=Path(d)/'home'; home.mkdir(); (home/'gateway-cli.pyz').write_bytes(old); (home/'config.json').write_text('unchanged')
            with patch.object(cli,'launcher_bin',return_value=Path(d)/'bin'), patch.object(updater,'releases',return_value=[release('v1.3.0-beta.1',True)]), patch.object(updater,'package',return_value=archive('1.3.0-beta.1')):
                self.assertEqual(cli.main(['--home',str(home),'update']),0)
                self.assertEqual(json.loads((home/'update.json').read_text())['channel'],'beta')
                self.assertEqual(cli.main(['--home',str(home),'update','--rollback']),0)
                self.assertEqual((home/'gateway-cli.pyz').read_bytes(),old)
                self.assertEqual((home/'config.json').read_text(),'unchanged')
    def test_background_throttle_and_disable(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            with patch.dict(os.environ, {'AXURION_NO_UPDATE_CHECK':'0'}), patch.object(updater.subprocess,'Popen') as spawn:
                updater.background(home,'1.0.0',cli.atomic); updater.background(home,'1.0.0',cli.atomic)
                self.assertEqual(spawn.call_count,1)
                (home/'update.json').write_text(json.dumps({'auto_check':False}))
                updater.background(home,'1.0.0',cli.atomic); self.assertEqual(spawn.call_count,1)
    def test_failure_restores_archive(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d); old=archive('1.0.0'); (home/'gateway-cli.pyz').write_bytes(old); local=home/'new.pyz'; local.write_bytes(archive('2.0.0'))
            with patch.object(cli,'install_archive',side_effect=OSError('failure')):
                self.assertEqual(cli.main(['--home',str(home),'update',str(local)]),1)
            self.assertEqual((home/'gateway-cli.pyz').read_bytes(),old)
