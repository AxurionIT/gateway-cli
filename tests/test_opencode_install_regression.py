from contextlib import contextmanager
import errno
import hashlib
import io
import json
import multiprocessing
import os
import stat
import subprocess
import sys
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from email.message import Message
import zipfile

from gateway_cli import opencode_install as installer

REAL_RUN = subprocess.run


def destination_key(path):
    return str(path.parent.resolve() / path.name)


class InstallerRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / 'home'
        self.bindir = self.root / 'bin'
        self.dest = self.bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
        self.receipt = self.home / 'axurion-opencode.json'
        self.binary = b'synthetic binary, never executed'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.name = 'axurion-opencode-darwin-arm64.zip'
        self.digest = hashlib.sha256(self.archive).hexdigest()
        self.checksum = f'{self.digest}  {self.name}\n'.encode()
        release = {'tag_name': 'axurion-v2.4.2', 'assets': [{'name': self.name}, {'name': 'SHA256SUMS'}]}
        self.enterContext(patch.object(installer, 'latest', return_value=release))
        self.enterContext(patch.object(installer, 'target', return_value='darwin-arm64'))
        self.enterContext(patch.object(installer, 'fetch', side_effect=lambda url, limit: self.checksum if url.endswith('SHA256SUMS') else self.archive))
        run = self.enterContext(patch.object(installer.subprocess, 'run'))
        run.return_value.returncode = 0
        run.return_value.stdout = 'opencode v2.4.2\n'

    def install(self):
        return installer.install(self.home, self.bindir)

    def test_symlink_creation_errors_are_not_silently_skipped(self):
        for method in ('test_existing_directory_alias_reuses_registered_entry', 'test_ambiguous_directory_aliases_fail_without_modification'):
            for code in (errno.ENOSPC, errno.EIO):
                with self.subTest(method=method, errno=code):
                    case = InstallerRegressionTests(method)
                    result = unittest.TestResult()
                    with patch.object(Path, 'symlink_to', side_effect=OSError(code, 'simulated failure')):
                        case.run(result)
                    self.assertEqual(len(result.errors), 1)
                    self.assertFalse(result.skipped)

    def test_symlink_unavailable_or_forbidden_is_skipped(self):
        for method in ('test_existing_directory_alias_reuses_registered_entry', 'test_ambiguous_directory_aliases_fail_without_modification'):
            for code in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP):
                with self.subTest(method=method, errno=code):
                    case = InstallerRegressionTests(method)
                    result = unittest.TestResult()
                    with patch.object(Path, 'symlink_to', side_effect=OSError(code, 'simulated failure')):
                        case.run(result)
                    self.assertEqual(len(result.skipped), 1)
                    self.assertFalse(result.errors)

    def test_existing_directory_alias_reuses_registered_entry(self):
        self.install()
        original = json.loads(self.receipt.read_text())
        alias = self.root / 'alias'
        try:
            alias.symlink_to(self.bindir, target_is_directory=True)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP):
                raise
            self.skipTest(f'directory symlink unavailable: {exc}')
        alias_key = str(alias / self.dest.name)
        entry = original['destinations'].pop(destination_key(self.dest))
        original['destinations'][alias_key] = entry
        self.receipt.write_text(json.dumps(original))
        self.install()
        updated = json.loads(self.receipt.read_text())
        self.assertEqual(list(updated['destinations']), [alias_key])
        self.assertEqual(updated['destinations'][alias_key]['sha256'], hashlib.sha256(self.dest.read_bytes()).hexdigest())

    def test_case_alias_reuses_registered_entry_on_case_insensitive_filesystem(self):
        self.bindir.mkdir()
        alias = self.root / 'BIN'
        if not alias.exists() or not alias.samefile(self.bindir):
            self.skipTest('filesystem is case-sensitive')
        self.install()
        state = json.loads(self.receipt.read_text())
        entry = state['destinations'].pop(destination_key(self.dest))
        alias_key = str(alias / self.dest.name)
        state['destinations'][alias_key] = entry
        self.receipt.write_text(json.dumps(state))
        self.install()
        self.assertEqual(list(json.loads(self.receipt.read_text())['destinations']), [alias_key])

    def test_case_alias_executable_name_reuses_entry(self):
        self.install()
        alias = self.dest.with_name(self.dest.name.upper())
        if not alias.exists() or not alias.samefile(self.dest):
            self.skipTest('filesystem is case-sensitive')
        state = json.loads(self.receipt.read_text())
        entry = state['destinations'].pop(destination_key(self.dest))
        state['destinations'][str(alias)] = entry
        self.receipt.write_text(json.dumps(state))
        self.install()
        entries = json.loads(self.receipt.read_text())['destinations']
        self.assertEqual(list(entries), [str(alias)])

    def test_case_distinct_hardlink_names_are_not_aliases(self):
        self.bindir.mkdir()
        self.dest.write_bytes(b'old')
        alias = self.dest.with_name(self.dest.name.upper())
        if alias.exists(): self.skipTest('filesystem is case-insensitive')
        os.link(self.dest, alias)
        self.home.mkdir()
        state = {'version': 2, 'destinations': {str(alias): {'sha256': hashlib.sha256(b'old').hexdigest()}}}
        self.receipt.write_text(json.dumps(state))
        with self.assertRaises(ValueError): self.install()
        self.assertEqual(self.dest.read_bytes(), b'old')
        self.assertEqual(json.loads(self.receipt.read_text()), state)

    def test_case_distinct_directories_remain_separate(self):
        self.bindir.mkdir()
        other = self.root / 'BIN'
        try:
            other.mkdir()
        except FileExistsError:
            self.skipTest('filesystem is case-insensitive')
        self.install()
        installer.install(self.home, other)
        entries = json.loads(self.receipt.read_text())['destinations']
        self.assertEqual(len(entries), 2)
        self.assertEqual(self.dest.read_bytes(), self.binary)
        self.assertEqual((other / self.dest.name).read_bytes(), self.binary)
        self.install()
        self.assertEqual(len(json.loads(self.receipt.read_text())['destinations']), 2)

    def test_ambiguous_directory_aliases_fail_without_modification(self):
        self.install()
        alias = self.root / 'alias'
        try:
            alias.symlink_to(self.bindir, target_is_directory=True)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP):
                raise
            self.skipTest(f'directory symlink unavailable: {exc}')
        state = json.loads(self.receipt.read_text())
        state['destinations'][str(alias / self.dest.name)] = dict(state['destinations'][destination_key(self.dest)])
        self.receipt.write_text(json.dumps(state))
        before = self.receipt.read_bytes()
        binary = self.dest.read_bytes()
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(self.dest.read_bytes(), binary)

    def test_missing_registered_parent_does_not_authorize_existing_binary(self):
        self.home.mkdir()
        self.bindir.mkdir()
        self.dest.write_bytes(b'unknown binary')
        state = {'version': 2, 'destinations': {str(self.root / 'missing' / self.dest.name): {'sha256': hashlib.sha256(self.dest.read_bytes()).hexdigest()}}}
        self.receipt.write_text(json.dumps(state))
        before = self.receipt.read_bytes()
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(self.dest.read_bytes(), b'unknown binary')

    def test_receipt_symlink_preserves_legacy_and_v2_targets(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home, bindir = root / 'home', root / 'bin'
                home.mkdir(); bindir.mkdir()
                dest = bindir / self.dest.name
                old = b'old managed binary'
                dest.write_bytes(old)
                entry = {'sha256': hashlib.sha256(old).hexdigest()}
                state = entry if legacy else {'version': 2, 'destinations': {destination_key(dest): entry, str(root / 'other' / dest.name): {'sha256': 'other'}}}
                target = root / 'shared.json'
                target.write_text(json.dumps(state))
                link = home / self.receipt.name
                try:
                    link.symlink_to(target)
                except OSError as exc:
                    if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
                    self.skipTest(f'file symlink unavailable: {exc}')
                installer.install(home, bindir)
                self.assertTrue(link.is_symlink())
                updated = json.loads(target.read_text())
                self.assertEqual(updated['destinations'][destination_key(dest)]['sha256'], hashlib.sha256(self.binary).hexdigest())
                if not legacy:
                    self.assertEqual(updated['destinations'][str(root / 'other' / dest.name)], {'sha256': 'other'})

    def test_broken_receipt_symlink_fails_without_modification(self):
        self.home.mkdir()
        missing = self.root / 'missing.json'
        try:
            self.receipt.symlink_to(missing)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        with self.assertRaises((ValueError, OSError)):
            self.install()
        self.assertTrue(self.receipt.is_symlink())
        self.assertFalse(missing.exists())
        self.assertFalse(self.dest.exists())

    def test_symlink_target_write_failure_preserves_link_and_binary(self):
        self.home.mkdir(); self.bindir.mkdir()
        old = b'old managed binary'
        self.dest.write_bytes(old)
        target = self.root / 'shared.json'
        original = json.dumps({'sha256': hashlib.sha256(old).hexdigest()})
        target.write_text(original)
        try:
            self.receipt.symlink_to(target)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        replace = os.replace
        def fail_receipt(source, dest):
            if Path(dest) == target.resolve(): raise OSError('simulated receipt failure')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_receipt):
            with self.assertRaises(OSError): self.install()
        self.assertTrue(self.receipt.is_symlink())
        self.assertEqual(target.read_text(), original)
        self.assertEqual(self.dest.read_bytes(), old)
        self.install()
        self.assertTrue(self.receipt.is_symlink())
        self.assertEqual(self.dest.read_bytes(), self.binary)

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits')
    def test_symlink_receipt_retains_target_permissions_after_both_writes(self):
        self.home.mkdir(); self.bindir.mkdir()
        self.dest.write_bytes(b'old')
        target = self.root / 'shared.json'
        target.write_text(json.dumps({'sha256': hashlib.sha256(b'old').hexdigest()}))
        target.chmod(0o644)
        try:
            self.receipt.symlink_to(target)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        self.install()
        self.assertTrue(self.receipt.is_symlink())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
        self.assertEqual(self.dest.read_bytes(), self.binary)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_receipt_preserves_explicit_deny_acl_and_xattr(self):
        self.home.mkdir()
        original = json.dumps({'version': 2, 'destinations': {}})
        self.receipt.write_text(original)
        REAL_RUN(['/usr/bin/xattr', '-w', 'org.axurion.test', 'preserve', str(self.receipt)], check=True)
        REAL_RUN(['/bin/chmod', '+a', 'everyone deny read', str(self.receipt)], check=True)
        before = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout
        self.assertIn('everyone deny read', before)
        try:
            installer._write_receipt(self.receipt, {'version': 2, 'destinations': {}})
        except (OSError, ValueError):
            self.assertEqual(self.receipt.stat().st_size, len(original))
        after = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout
        self.assertIn('everyone deny read', after)
        REAL_RUN(['/bin/chmod', '-a', 'everyone deny read', str(self.receipt)], check=True)
        xattr = REAL_RUN(['/usr/bin/xattr', '-p', 'org.axurion.test', str(self.receipt)], capture_output=True, text=True, check=True)
        self.assertEqual(xattr.stdout.strip(), 'preserve')

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_inherited_acl_does_not_expand_existing_receipt_access(self):
        self.home.mkdir()
        original = b'{"version": 2, "destinations": {}}'
        self.receipt.write_bytes(original)
        self.receipt.chmod(0o600)
        REAL_RUN(['/bin/chmod', '+a', 'everyone allow read,file_inherit', str(self.home)], check=True)
        before = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(' allow read', before)
        try:
            installer._write_receipt(self.receipt, {'version': 2, 'destinations': {'new': {}}})
        except (OSError, ValueError):
            self.assertEqual(self.receipt.read_bytes(), original)
        after = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(' allow read', after)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_inherited_acl_does_not_expand_new_receipt_access(self):
        self.home.mkdir()
        REAL_RUN(['/bin/chmod', '+a', 'everyone allow read,file_inherit', str(self.home)], check=True)
        try:
            installer._write_receipt(self.receipt, {'version': 2, 'destinations': {}})
        except (OSError, ValueError):
            self.assertFalse(self.receipt.exists())
            return
        after = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(' allow read', after)
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)

    @unittest.skipIf(os.name == 'nt', 'POSIX umask')
    def test_restrictive_umask_allows_install_and_retry(self):
        self.home.mkdir(); self.bindir.mkdir()
        self.binary = b'#!/bin/sh\necho opencode v2.4.2\n'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        with patch.object(installer.subprocess, 'run', side_effect=REAL_RUN):
            original = os.umask(0o777)
            try:
                self.install()
                for path in (installer._lock_path(self.receipt), installer._lock_path(self.dest)):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o600, 0o600)
                self.install()
            finally:
                os.umask(original)
        self.assertEqual(self.dest.read_bytes(), self.binary)

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits')
    def test_existing_lock_permissions_are_unchanged(self):
        self.home.mkdir(); self.bindir.mkdir()
        for path in (installer._lock_path(self.receipt), installer._lock_path(self.dest)):
            path.touch()
            path.chmod(0o640)
        self.install()
        for path in (installer._lock_path(self.receipt), installer._lock_path(self.dest)):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    @unittest.skipIf(os.name == 'nt', 'POSIX umask')
    def test_restrictive_umask_allows_private_receipt(self):
        self.home.mkdir()
        original = os.umask(0o777)
        try:
            installer._write_receipt(self.receipt, {'ok': True})
        finally:
            os.umask(original)
        self.assertEqual(json.loads(self.receipt.read_text()), {'ok': True})
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_insecure_temporary_mode_fails_before_writing(self):
        self.home.mkdir()
        original = tempfile.NamedTemporaryFile
        created = []
        def insecure(*args, **kwargs):
            output = original(*args, **kwargs)
            os.chmod(output.name, 0o644)
            created.append(output.name)
            return output
        with patch.object(installer.tempfile, 'NamedTemporaryFile', side_effect=insecure):
            with self.assertRaises((ValueError, OSError)):
                installer._write_receipt(self.receipt, {'secret': 'secret'})
        self.assertFalse(self.receipt.exists())
        self.assertTrue(created)
        self.assertFalse(Path(created[0]).exists())

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_changed_acl_after_metadata_copy_is_not_published(self):
        self.home.mkdir()
        original = b'original'
        self.receipt.write_bytes(original)
        real_acl = getattr(installer, '_darwin_acl', lambda fd: None)
        calls = 0
        def changed(fd):
            nonlocal calls
            calls += 1
            if calls == 3: return b'unexpected extra ACL'
            return real_acl(fd)
        with patch.object(installer, '_darwin_acl', side_effect=changed, create=True):
            with self.assertRaises((ValueError, OSError)):
                installer._write_receipt(self.receipt, {'ok': True})
        self.assertEqual(self.receipt.read_bytes(), original)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS ACL')
    def test_receipt_preserves_explicit_allow_acl(self):
        self.home.mkdir()
        self.receipt.write_text('{}')
        REAL_RUN(['/bin/chmod', '+a', 'everyone allow read', str(self.receipt)], check=True)
        before = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout.splitlines()[1:]
        self.assertTrue(before)
        installer._write_receipt(self.receipt, {'ok': True})
        after = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout.splitlines()[1:]
        self.assertEqual(after, before)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS metadata')
    def test_receipt_update_refreshes_mtime_and_preserves_security_metadata(self):
        self.home.mkdir()
        self.receipt.write_text('{"old": true}')
        self.receipt.chmod(0o640)
        REAL_RUN(['/bin/chmod', '+a', 'everyone allow read', str(self.receipt)], check=True)
        REAL_RUN(['/usr/bin/xattr', '-w', 'org.axurion.test', 'preserve', str(self.receipt)], check=True)
        os.utime(self.receipt, (946684800, 946684800))
        before = self.receipt.stat()
        acl = REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout.splitlines()[1:]
        start = time.time() - 2
        installer._write_receipt(self.receipt, {'new': True})
        after = self.receipt.stat()
        self.assertGreaterEqual(after.st_mtime, start)
        self.assertEqual(json.loads(self.receipt.read_text()), {'new': True})
        self.assertEqual((after.st_uid, after.st_gid, stat.S_IMODE(after.st_mode)), (before.st_uid, before.st_gid, stat.S_IMODE(before.st_mode)))
        self.assertEqual(REAL_RUN(['/bin/ls', '-le', str(self.receipt)], capture_output=True, text=True, check=True).stdout.splitlines()[1:], acl)
        self.assertEqual(REAL_RUN(['/usr/bin/xattr', '-p', 'org.axurion.test', str(self.receipt)], capture_output=True, text=True, check=True).stdout.strip(), 'preserve')

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS metadata')
    def test_receipt_timestamp_update_failure_preserves_original(self):
        self.home.mkdir()
        original = b'{"old": true}'
        self.receipt.write_bytes(original)
        os.utime(self.receipt, (946684800, 946684800))
        with patch.object(installer.os, 'utime', side_effect=OSError('timestamp failure')):
            with self.assertRaisesRegex(OSError, 'timestamp failure'):
                installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertEqual(self.receipt.stat().st_mtime, 946684800)
        self.assertEqual(list(self.home.iterdir()), [self.receipt])

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS xattr')
    def test_receipt_preserves_xattr_and_owner(self):
        self.home.mkdir()
        self.receipt.write_text(json.dumps({'version': 2, 'destinations': {}}))
        REAL_RUN(['/usr/bin/xattr', '-w', 'org.axurion.test', 'preserve', str(self.receipt)], check=True)
        before = self.receipt.stat()
        self.install()
        after = self.receipt.stat()
        self.assertEqual((after.st_uid, after.st_gid), (before.st_uid, before.st_gid))
        xattr = REAL_RUN(['/usr/bin/xattr', '-p', 'org.axurion.test', str(self.receipt)], capture_output=True, text=True, check=True)
        self.assertEqual(xattr.stdout.strip(), 'preserve')

    def test_linux_receipt_preserves_xattrs_and_removes_inherited_attributes(self):
        self.home.mkdir()
        self.receipt.write_text('{"old": true}')
        self.receipt.chmod(0o640)
        before = self.receipt.stat()
        attributes = {before.st_ino: {'user.keep': b'value', 'system.posix_acl_access': b'acl'}}
        def attrs(fd):
            return attributes.setdefault(os.fstat(fd).st_ino, {'user.inherited': b'extra'})
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', side_effect=lambda fd: list(attrs(fd)), create=True), \
             patch.object(installer.os, 'getxattr', side_effect=lambda fd, name: attrs(fd)[name], create=True), \
             patch.object(installer.os, 'setxattr', side_effect=lambda fd, name, value: attrs(fd).__setitem__(name, value), create=True), \
             patch.object(installer.os, 'removexattr', side_effect=lambda fd, name: attrs(fd).__delitem__(name), create=True):
            installer._write_receipt(self.receipt, {'new': True})
        after = self.receipt.stat()
        self.assertEqual(json.loads(self.receipt.read_text()), {'new': True})
        self.assertEqual((after.st_uid, after.st_gid, stat.S_IMODE(after.st_mode)), (before.st_uid, before.st_gid, 0o640))
        self.assertEqual(attributes[after.st_ino], {'user.keep': b'value', 'system.posix_acl_access': b'acl'})

    def test_linux_xattr_copy_failure_keeps_original(self):
        self.home.mkdir()
        original = b'{"old": true}'
        self.receipt.write_bytes(original)
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', return_value=['user.keep'], create=True), \
             patch.object(installer.os, 'getxattr', return_value=b'value', create=True), \
             patch.object(installer.os, 'setxattr', side_effect=OSError('denied'), create=True):
            with self.assertRaises(OSError):
                installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertEqual(list(self.home.iterdir()), [self.receipt])

    def test_linux_mismatched_copied_xattr_keeps_original(self):
        self.home.mkdir()
        original = b'{"old": true}'
        self.receipt.write_bytes(original)
        source_inode = self.receipt.stat().st_ino
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', side_effect=lambda fd: ['user.keep'] if os.fstat(fd).st_ino == source_inode else [], create=True), \
             patch.object(installer.os, 'getxattr', return_value=b'value', create=True), \
             patch.object(installer.os, 'setxattr', return_value=None, create=True):
            with self.assertRaisesRegex(ValueError, 'metadados'):
                installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_linux_inherited_acl_is_removed_before_writing(self):
        self.home.mkdir()
        attrs = {'system.posix_acl_access': b'inherited'}
        def remove(fd, name):
            self.assertEqual(os.fstat(fd).st_size, 0)
            del attrs[name]
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', side_effect=lambda fd: list(attrs), create=True), \
             patch.object(installer.os, 'getxattr', side_effect=lambda fd, name: attrs[name], create=True), \
             patch.object(installer.os, 'removexattr', side_effect=remove, create=True):
            installer._write_receipt(self.receipt, {'secret': 'secret'})
        self.assertEqual(json.loads(self.receipt.read_text()), {'secret': 'secret'})
        self.assertEqual(attrs, {})

    def test_linux_filesystem_without_xattrs_can_update_receipt(self):
        self.home.mkdir()
        self.receipt.write_text('{"old": true}')
        self.receipt.chmod(0o640)
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', side_effect=OSError(errno.ENOTSUP, 'not supported'), create=True):
            installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(json.loads(self.receipt.read_text()), {'new': True})
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o640)

    def test_linux_new_receipt_is_private(self):
        self.home.mkdir()
        with patch.object(installer.platform, 'system', return_value='Linux'), \
             patch.object(installer.os, 'listxattr', return_value=[], create=True):
            installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(json.loads(self.receipt.read_text()), {'new': True})
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)

    def test_windows_new_receipt_does_not_require_posix_permissions(self):
        self.home.mkdir()
        create = tempfile.NamedTemporaryFile
        def inherited(*args, **kwargs):
            output = create(*args, **kwargs)
            os.chmod(output.name, 0o644)
            return output
        with patch.object(installer.platform, 'system', return_value='Windows'), \
             patch.object(installer.tempfile, 'NamedTemporaryFile', side_effect=inherited):
            installer._write_receipt(self.receipt, {'new': True})
        self.assertEqual(json.loads(self.receipt.read_text()), {'new': True})
        self.assertEqual(list(self.home.iterdir()), [self.receipt])

    def test_windows_preserves_entries_and_symlink_on_install(self):
        self.home.mkdir()
        target = self.root / 'shared.json'
        target.write_text(json.dumps({'version': 2, 'destinations': {'other': {'sha256': 'other'}}}))
        try:
            self.receipt.symlink_to(target)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        with patch.object(installer.platform, 'system', return_value='Windows'):
            self.install()
            self.install()
        self.assertTrue(self.receipt.is_symlink())
        entries = json.loads(target.read_text())['destinations']
        self.assertEqual(entries['other'], {'sha256': 'other'})
        self.assertEqual(entries[destination_key(self.dest)]['sha256'], hashlib.sha256(self.binary).hexdigest())

    def test_windows_receipt_write_fsync_and_replace_failures_preserve_original(self):
        self.home.mkdir()
        original = b'{"old": true}'
        self.receipt.write_bytes(original)
        create = tempfile.NamedTemporaryFile
        def fail_write(*args, **kwargs):
            output = create(*args, **kwargs)
            output.write = lambda data: (_ for _ in ()).throw(OSError('write failure'))
            return output
        for stage in ('write', 'fsync', 'replace'):
            with self.subTest(stage=stage), patch.object(installer.platform, 'system', return_value='Windows'):
                failure = patch.object(installer.tempfile, 'NamedTemporaryFile', side_effect=fail_write) if stage == 'write' else patch.object(installer.os, stage, side_effect=OSError(stage + ' failure'))
                with failure, self.assertRaisesRegex(OSError, stage + ' failure'):
                    installer._write_receipt(self.receipt, {'new': True})
                self.assertEqual(self.receipt.read_bytes(), original)
                self.assertEqual(list(self.home.iterdir()), [self.receipt])

    def test_windows_pending_receipt_recovers_after_binary_replace_failure(self):
        with patch.object(installer.platform, 'system', return_value='Windows'):
            self.install()
            old = self.dest.read_bytes()
            self.binary = b'updated synthetic binary'
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('opencode', self.binary)
                bundle.writestr('LICENSE', 'MIT')
            self.archive = archive.getvalue()
            self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
            replace = os.replace
            def fail_binary(source, dest):
                if Path(dest) == self.dest: raise OSError('binary failure')
                return replace(source, dest)
            with patch.object(installer.os, 'replace', side_effect=fail_binary):
                with self.assertRaisesRegex(OSError, 'binary failure'): self.install()
            pending = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
            self.assertEqual(pending['previous_sha256'], hashlib.sha256(old).hexdigest())
            self.assertEqual(self.dest.read_bytes(), old)
            self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)
        self.assertNotIn('previous_sha256', json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)])

    def test_unsupported_security_metadata_platform_preserves_original(self):
        self.home.mkdir()
        original = b'{"version": 2, "destinations": {}}'
        self.receipt.write_bytes(original)
        with patch.object(installer.platform, 'system', return_value='unsupported'):
            with self.assertRaisesRegex(ValueError, 'metadados'): self.install()
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertFalse(self.dest.exists())

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits')
    def test_new_receipt_stays_private(self):
        self.install()
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)

    def test_receipt_target_collision_rejected_before_lock(self):
        self.home.mkdir(); self.bindir.mkdir()
        for name in (self.dest.name, '.' + self.dest.name + '.lock'):
            with self.subTest(target=name):
                target = self.bindir / name
                original = b'{"version": 2, "destinations": {}}'
                target.write_bytes(original)
                try:
                    self.receipt.symlink_to(target)
                except OSError as exc:
                    if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
                    self.skipTest(f'file symlink unavailable: {exc}')
                try:
                    with patch.object(installer, '_destination_lock', side_effect=AssertionError('lock entered')):
                        with self.assertRaisesRegex(ValueError, '[Cc]olis'):
                            self.install()
                    self.assertTrue(self.receipt.is_symlink())
                    self.assertEqual(target.read_bytes(), original)
                finally:
                    self.receipt.unlink(); target.unlink()

    def test_lock_symlink_to_receipt_is_rejected_before_lock(self):
        self.home.mkdir(); self.bindir.mkdir()
        original = b'{"version": 2, "destinations": {}}'
        self.receipt.write_bytes(original)
        lock = self.bindir / ('.' + self.dest.name + '.lock')
        try:
            lock.symlink_to(self.receipt)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        with patch.object(installer, '_destination_lock', side_effect=AssertionError('lock entered')):
            with self.assertRaisesRegex(ValueError, '[Cc]olis'):
                self.install()
        self.assertTrue(lock.is_symlink())
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertFalse(self.dest.exists())

    def test_hardlinked_receipt_is_rejected_without_breaking_links(self):
        self.home.mkdir()
        shared = self.root / 'shared.json'
        original = json.dumps({'version': 2, 'destinations': {}})
        shared.write_text(original)
        os.link(shared, self.receipt)
        with self.assertRaises((ValueError, OSError)):
            self.install()
        self.assertTrue(shared.samefile(self.receipt))
        self.assertEqual(shared.read_text(), original)
        self.assertFalse(self.dest.exists())

    def test_update_preserves_extra_fields_of_managed_destination(self):
        self.install()
        state = json.loads(self.receipt.read_text())
        state['destinations'][destination_key(self.dest)]['custom'] = {'keep': [1, 2]}
        self.receipt.write_text(json.dumps(state))
        self.install()
        entry = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
        self.assertEqual(entry['custom'], {'keep': [1, 2]})
        self.assertNotIn('previous_sha256', entry)

    def test_pending_receipt_retains_custom_fields_on_recovery(self):
        self.install()
        state = json.loads(self.receipt.read_text())
        state['destinations'][destination_key(self.dest)]['custom'] = 'kept'
        self.receipt.write_text(json.dumps(state))
        replace = os.replace
        def fail_binary(source, dest):
            if Path(dest) == self.dest: raise OSError('binary failure')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_binary):
            with self.assertRaisesRegex(OSError, 'binary failure'): self.install()
        entry = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
        self.assertEqual(entry['custom'], 'kept')
        self.assertIn('previous_sha256', entry)
        self.install()
        entry = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
        self.assertEqual(entry['custom'], 'kept')
        self.assertNotIn('previous_sha256', entry)

    def test_multiple_destinations_preserve_entries_and_recover_pending(self):
        self.install()
        first = self.dest
        self.bindir = self.root / 'second'
        self.dest = self.bindir / first.name
        self.binary = b'second binary'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        self.install()
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt['version'], 2)
        self.assertEqual(receipt['destinations'][destination_key(first)]['sha256'], hashlib.sha256(first.read_bytes()).hexdigest())
        self.assertEqual(receipt['destinations'][destination_key(self.dest)]['sha256'], hashlib.sha256(self.binary).hexdigest())
        self.bindir, self.dest = first.parent, first
        self.install()
        self.assertEqual(len(json.loads(self.receipt.read_text())['destinations']), 2)

    def test_pending_recovery_preserves_other_destination(self):
        self.install()
        first = self.dest
        second = self.root / 'second'
        installer.install(self.home, second)
        other = second / first.name
        self.binary = b'updated first binary'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        replace = os.replace
        def fail_binary(source, dest):
            if Path(dest) == first: raise PermissionError('interrupted')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_binary):
            with self.assertRaises(PermissionError): self.install()
        pending = json.loads(self.receipt.read_text())['destinations']
        entry = pending[destination_key(first)]
        self.assertEqual(entry['previous_sha256'], hashlib.sha256(first.read_bytes()).hexdigest())
        self.assertEqual(entry['sha256'], hashlib.sha256(self.binary).hexdigest())
        self.assertEqual(pending[destination_key(other)]['sha256'], hashlib.sha256(other.read_bytes()).hexdigest())
        self.install()
        receipt = json.loads(self.receipt.read_text())['destinations']
        self.assertNotIn('previous_sha256', receipt[destination_key(first)])
        self.assertEqual(receipt[destination_key(other)]['sha256'], hashlib.sha256(other.read_bytes()).hexdigest())

    def test_legacy_migration_waits_for_matching_destination_and_is_single_use(self):
        self.home.mkdir()
        old = b'legacy binary'
        legacy = {'tag': 'old', 'sha256': hashlib.sha256(old).hexdigest()}
        self.receipt.write_text(json.dumps(legacy))
        self.install()  # absent destination must not consume the legacy authorization
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt['legacy'], legacy)
        other = self.root / 'other'
        other.mkdir()
        dest = other / self.dest.name
        dest.write_bytes(old)
        installer.install(self.home, other)
        receipt = json.loads(self.receipt.read_text())
        self.assertNotIn('legacy', receipt)
        self.assertEqual(len(receipt['destinations']), 2)
        third = self.root / 'third'
        third.mkdir()
        third_dest = third / self.dest.name
        third_dest.write_bytes(old)
        with self.assertRaises(ValueError):
            installer.install(self.home, third)
        self.assertEqual(third_dest.read_bytes(), old)

    def test_legacy_pending_migration_accepts_previous_hash_and_rejects_mismatch(self):
        self.home.mkdir(); self.bindir.mkdir()
        old = b'old legacy'
        legacy = {'sha256': hashlib.sha256(b'new legacy').hexdigest(), 'previous_sha256': hashlib.sha256(old).hexdigest()}
        self.receipt.write_text(json.dumps(legacy))
        self.dest.write_bytes(b'unrelated')
        with self.assertRaises(ValueError): self.install()
        self.assertEqual(json.loads(self.receipt.read_text()), legacy)
        self.dest.write_bytes(old)
        self.install()
        receipt = json.loads(self.receipt.read_text())
        self.assertNotIn('legacy', receipt)
        self.assertIn(destination_key(self.dest), receipt['destinations'])

    def test_legacy_migration_interrupted_before_replace_is_recoverable_once(self):
        self.home.mkdir(); self.bindir.mkdir()
        old = b'legacy before interruption'
        self.dest.write_bytes(old)
        self.receipt.write_text(json.dumps({'sha256': hashlib.sha256(old).hexdigest()}))
        replace = os.replace
        def fail_binary(source, dest):
            if Path(dest) == self.dest: raise PermissionError('interrupted')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_binary):
            with self.assertRaises(PermissionError): self.install()
        pending = json.loads(self.receipt.read_text())
        self.assertNotIn('legacy', pending)
        self.assertEqual(pending['destinations'][destination_key(self.dest)]['previous_sha256'], hashlib.sha256(old).hexdigest())
        self.assertEqual(self.dest.read_bytes(), old)
        self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)

    def test_legacy_migration_interrupted_after_replace_is_recoverable(self):
        self.home.mkdir(); self.bindir.mkdir()
        old = b'legacy before interruption'
        self.dest.write_bytes(old)
        self.receipt.write_text(json.dumps({'sha256': hashlib.sha256(old).hexdigest()}))
        replace = os.replace
        def interrupt(source, dest):
            result = replace(source, dest)
            if Path(dest) == self.dest: raise KeyboardInterrupt()
            return result
        with patch.object(installer.os, 'replace', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt): self.install()
        pending = json.loads(self.receipt.read_text())
        self.assertNotIn('legacy', pending)
        self.assertEqual(pending['destinations'][destination_key(self.dest)]['sha256'], hashlib.sha256(self.binary).hexdigest())
        self.assertEqual(self.dest.read_bytes(), self.binary)
        self.install()
        self.assertNotIn('previous_sha256', json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)])

    def test_invalid_receipt_is_not_discarded(self):
        self.home.mkdir()
        self.receipt.write_text('null')
        with self.assertRaises(ValueError): self.install()
        self.assertEqual(self.receipt.read_text(), 'null')
        self.assertFalse(self.dest.exists())

    def test_invalid_destination_entry_does_not_consume_legacy(self):
        self.home.mkdir(); self.bindir.mkdir()
        old = b'old'
        self.dest.write_bytes(old)
        state = {'version': 2, 'destinations': {destination_key(self.dest): None}, 'legacy': {'sha256': hashlib.sha256(old).hexdigest()}}
        self.receipt.write_text(json.dumps(state))
        with self.assertRaises(ValueError): self.install()
        self.assertEqual(json.loads(self.receipt.read_text()), state)
        self.assertEqual(self.dest.read_bytes(), old)

    def test_checksum_uppercase_and_binary_mode(self):
        for checksum in (f'{self.digest.upper()}  {self.name}\n', f'{self.digest} *{self.name}\n'):
            with self.subTest(checksum=checksum):
                self.checksum = checksum.encode()
                self.install()
                self.assertEqual(self.dest.read_bytes(), self.binary)

    def test_checksum_rejects_duplicate_and_wrong_digest(self):
        for checksum in (f'{self.digest}  {self.name}\n{self.digest.upper()} *{self.name}\n', f'{"0" * 64}  {self.name}\n'):
            with self.subTest(checksum=checksum):
                self.dest.unlink(missing_ok=True)
                self.checksum = checksum.encode()
                with self.assertRaises(ValueError):
                    self.install()
                self.assertFalse(self.dest.exists())

    def test_receipt_write_failure_never_strands_install(self):
        self.install()
        old = self.dest.read_bytes()
        self.binary = b'new synthetic binary'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        replace = os.replace
        def fail_receipt(source, dest):
            if Path(dest) == self.receipt.parent.resolve() / self.receipt.name:
                raise OSError('simulated receipt failure')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_receipt):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(self.dest.read_bytes(), old)
        self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)

    def test_interrupt_after_binary_replace_is_recoverable(self):
        self.install()
        self.binary = b'new synthetic binary'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        replace = os.replace
        def interrupt(source, dest):
            result = replace(source, dest)
            if Path(dest) == self.dest:
                raise KeyboardInterrupt()
            return result
        with patch.object(installer.os, 'replace', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)
        self.install()
        self.assertEqual(json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]['sha256'], hashlib.sha256(self.binary).hexdigest())

    def test_failure_after_pending_receipt_recovers_old_binary(self):
        self.install()
        original = self.dest.read_bytes()
        self.binary = b'new synthetic binary'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('opencode', self.binary)
            bundle.writestr('LICENSE', 'MIT')
        self.archive = archive.getvalue()
        self.checksum = f'{hashlib.sha256(self.archive).hexdigest()}  {self.name}\n'.encode()
        replace = os.replace
        def fail_binary(source, dest):
            if Path(dest) == self.dest:
                raise PermissionError('simulated locked executable')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_binary):
            with self.assertRaises(PermissionError):
                self.install()
        self.assertEqual(self.dest.read_bytes(), original)
        pending = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
        self.assertEqual(pending['previous_sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual(pending['sha256'], hashlib.sha256(self.binary).hexdigest())
        self.assertNotEqual(pending['previous_sha256'], pending['sha256'])
        self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)
        receipt = json.loads(self.receipt.read_text())['destinations'][destination_key(self.dest)]
        self.assertEqual(receipt['sha256'], hashlib.sha256(self.binary).hexdigest())
        self.assertNotIn('previous_sha256', receipt)

    def test_first_install_interrupted_after_replace_is_recoverable(self):
        replace = os.replace
        def interrupt(source, dest):
            result = replace(source, dest)
            if Path(dest) == self.dest:
                raise KeyboardInterrupt()
            return result
        with patch.object(installer.os, 'replace', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.install()
        self.install()
        self.assertEqual(self.dest.read_bytes(), self.binary)

    def test_pending_receipt_does_not_authorize_unrelated_binary(self):
        self.install()
        replace = os.replace
        def fail_binary(source, dest):
            if Path(dest) == self.dest:
                raise PermissionError('simulated locked executable')
            return replace(source, dest)
        with patch.object(installer.os, 'replace', side_effect=fail_binary):
            with self.assertRaises(PermissionError):
                self.install()
        self.dest.write_bytes(b'unrelated user binary')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.dest.read_bytes(), b'unrelated user binary')

    def test_managed_executable_symlink_is_not_replaced(self):
        self.home.mkdir(); self.bindir.mkdir()
        target = self.root / 'executable'
        target.write_bytes(b'old')
        try:
            self.dest.symlink_to(target)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        original = json.dumps({'version': 2, 'destinations': {destination_key(self.dest): {'sha256': hashlib.sha256(b'old').hexdigest()}}})
        self.receipt.write_text(original)
        with self.assertRaises((ValueError, OSError)):
            self.install()
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual(target.read_bytes(), b'old')
        self.assertEqual(self.receipt.read_text(), original)

    def test_broken_executable_symlink_is_not_replaced(self):
        self.bindir.mkdir()
        missing = self.root / 'missing'
        try:
            self.dest.symlink_to(missing)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
            self.skipTest(f'file symlink unavailable: {exc}')
        with self.assertRaises((ValueError, OSError)):
            self.install()
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual(os.readlink(self.dest), str(missing))
        self.assertFalse(self.receipt.exists())

    def test_unmanaged_or_modified_binary_is_not_overwritten(self):
        self.bindir.mkdir()
        self.dest.write_bytes(b'user binary')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.dest.read_bytes(), b'user binary')
        self.dest.unlink()
        self.install()
        self.dest.write_bytes(b'modified binary')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.dest.read_bytes(), b'modified binary')


def hold_destination(path, ready, release):
    with installer._destination_lock(Path(path)):
        ready.set()
        if not release.wait(15): raise RuntimeError('timed out')


def inverted_locks(first, second, barrier, results):
    original = installer._destination_lock
    calls = 0
    @contextmanager
    def monitored(path, blocking=True):
        nonlocal calls
        calls += 1
        with original(path, blocking=blocking) as acquired:
            if calls == 1 and acquired:
                barrier.wait(timeout=10)
            if calls == 2:
                results.put(('attempt', bool(acquired)))
                barrier.wait(timeout=10)
            yield acquired
    try:
        with patch.object(installer, '_destination_lock', side_effect=monitored):
            with installer._lock_pair(Path(first), Path(second)):
                results.put(('completed', first))
    except BaseException as exc:
        results.put(('error', str(exc)))


def backoff_install(home, bindir, events, results):
    sleep = installer.time.sleep
    def wait(delay):
        events['backoff'].set()
        if not events['backoff_release'].wait(10): raise RuntimeError('timed out')
        sleep(delay)
    with patch.object(installer.time, 'sleep', side_effect=wait):
        concurrent_install(home, bindir, 'A', events, results, False)


def probe_install(home, bindir, label, events, results, pause):
    import fcntl
    original = installer._destination_lock
    probed = False
    @contextmanager
    def monitored(path, blocking=True):
        nonlocal probed
        if not probed and label == 'B' and Path(path).parent.resolve() == Path(home).resolve():
            probed = True
            with installer._lock_path(path).open('a+b') as probe:
                try:
                    fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    results.put(('probe', 'blocked'))
                else:
                    results.put(('probe', 'acquired'))
                    fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
        with original(path, blocking=blocking) as acquired:
            yield acquired
    with patch.object(installer, '_destination_lock', side_effect=monitored):
        concurrent_install(home, bindir, label, events, results, pause)


def concurrent_install(home, bindir, label, events, results, pause):
    binary = f'synthetic-{label}'.encode()
    name = 'axurion-opencode-darwin-arm64.zip'
    tag = 'axurion-v2.0.1' if label == 'A' else 'axurion-v2.0.2'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.writestr('opencode', binary)
        bundle.writestr('LICENSE', 'MIT')
    archive = buffer.getvalue()
    checksum = f'{hashlib.sha256(archive).hexdigest()}  {name}\n'.encode()
    release = {'tag_name': tag, 'assets': [{'name': name}, {'name': 'SHA256SUMS'}]}
    write_receipt = installer._write_receipt
    writes = 0
    def write(path, value):
        nonlocal writes
        writes += 1
        if pause and writes == (1 if pause == 'first' else 2):
            events['paused'].set()
            if pause == 'crash':
                events['crash_pipe'].recv()
            elif not events['release'].wait(15): raise RuntimeError('timed out waiting for release')
        write_receipt(path, value)
    def fetch(url, limit):
        return checksum if url.endswith('SHA256SUMS') else archive
    original_lock = installer._destination_lock
    locks = 0
    @contextmanager
    def lock(path, blocking=True):
        nonlocal locks
        locks += 1
        with original_lock(path, blocking=blocking) as acquired:
            if not blocking and not acquired:
                events[label + ('_receipt_lock' if locks == 1 else '_dest_lock')].set()
            yield acquired
    try:
        with patch.object(installer, 'latest', return_value=release), patch.object(installer, 'target', return_value='darwin-arm64'), patch.object(installer, 'fetch', side_effect=fetch), patch.object(installer, '_write_receipt', side_effect=write), patch.object(installer, '_destination_lock', side_effect=lock), patch.object(installer.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'opencode v' + tag.removeprefix('axurion-v') + '\n'
            installer.install(Path(home), Path(bindir))
        results.put((label, 'ok'))
    except BaseException as exc:
        results.put((label, type(exc).__name__ + ': ' + str(exc)))


class ConcurrentInstallTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX nonblocking probe')
    def test_contended_second_lock_releases_first_then_progresses(self):
        import fcntl
        ctx = multiprocessing.get_context('spawn')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, bindir = root / 'a-home', root / 'z-bin'
            home.mkdir(); bindir.mkdir()
            dest = bindir / 'axurion-opencode'
            receipt = home / 'axurion-opencode.json'
            ready, release = ctx.Event(), ctx.Event()
            events = {name: ctx.Event() for name in ('paused', 'release', 'backoff', 'backoff_release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
            results = ctx.Queue()
            holder = ctx.Process(target=hold_destination, args=(str(dest), ready, release))
            worker = ctx.Process(target=backoff_install, args=(str(home), str(bindir), events, results))
            try:
                holder.start()
                self.assertTrue(ready.wait(10))
                worker.start()
                self.assertTrue(events['A_dest_lock'].wait(10))
                self.assertTrue(events['backoff'].wait(10))
                with installer._lock_path(receipt).open('a+b') as probe:
                    fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
                release.set()
                events['backoff_release'].set()
                worker.join(15)
                self.assertFalse(worker.is_alive())
                self.assertEqual(results.get(timeout=3), ('A', 'ok'))
                self.assertTrue(dest.exists())
            finally:
                release.set()
                events['backoff_release'].set()
                for process in (holder, worker):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_inverted_case_alias_lock_pairs_both_progress(self):
        ctx = multiprocessing.get_context('spawn')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mixed = root / 'MixedCase'
            mixed.mkdir()
            alias = root / 'mixedcase'
            if not alias.exists(): self.skipTest('filesystem is case-sensitive')
            first, second = mixed / 'first', mixed / 'second'
            barrier, results = ctx.Barrier(2), ctx.Queue()
            a = ctx.Process(target=inverted_locks, args=(str(first), str(second), barrier, results))
            b = ctx.Process(target=inverted_locks, args=(str(alias / 'second'), str(alias / 'first'), barrier, results))
            try:
                a.start(); b.start()
                self.assertEqual(sorted(results.get(timeout=10) for _ in range(2)), [('attempt', False), ('attempt', False)])
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual({results.get(timeout=3)[0] for _ in range(2)}, {'completed'})
            finally:
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_inverted_lock_pairs_release_and_both_progress(self):
        ctx = multiprocessing.get_context('spawn')
        barrier, results = ctx.Barrier(2), ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / 'first', root / 'second'
            a = ctx.Process(target=inverted_locks, args=(str(first), str(second), barrier, results))
            b = ctx.Process(target=inverted_locks, args=(str(second), str(first), barrier, results))
            try:
                a.start(); b.start()
                self.assertEqual(sorted(results.get(timeout=10) for _ in range(2)), [('attempt', False), ('attempt', False)])
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual(sorted(results.get(timeout=3) for _ in range(2)), sorted([('completed', str(first)), ('completed', str(second))]))
            finally:
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_distinct_homes_symlinked_to_shared_target_serialize(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home_a, home_b = root / 'home-a', root / 'home-b'
            home_a.mkdir(); home_b.mkdir()
            target = root / 'shared.json'
            target.write_text(json.dumps({'version': 2, 'destinations': {}}))
            links = [home / 'axurion-opencode.json' for home in (home_a, home_b)]
            try:
                for link in links: link.symlink_to(target)
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
                self.skipTest(f'file symlink unavailable: {exc}')
            first, second = root / 'bin-a', root / 'bin-b'
            a = ctx.Process(target=concurrent_install, args=(str(home_a), str(first), 'A', events, results, 'first'))
            b = ctx.Process(target=concurrent_install, args=(str(home_b), str(second), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_receipt_lock'].wait(10))
                b.join(1)
                blocked = b.is_alive()
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual(sorted(results.get(timeout=3) for _ in range(2)), [('A', 'ok'), ('B', 'ok')])
                self.assertTrue(blocked, 'writers must serialize on shared target')
                self.assertTrue(all(link.is_symlink() for link in links))
                entries = json.loads(target.read_text())['destinations']
                name = 'axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode'
                for path in (first / name, second / name):
                    self.assertEqual(entries[destination_key(path)]['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(len(entries), 2)
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_shared_symlink_target_lock_released_after_process_death(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        events['crash_pipe'], pipe = ctx.Pipe(duplex=False)
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home_a, home_b, first, second = root / 'a', root / 'b', root / 'bin-a', root / 'bin-b'
            home_a.mkdir(); home_b.mkdir(); first.mkdir()
            name = 'axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode'
            dest = first / name
            dest.write_bytes(b'old')
            target = root / 'shared.json'
            target.write_text(json.dumps({'sha256': hashlib.sha256(b'old').hexdigest()}))
            links = [home / 'axurion-opencode.json' for home in (home_a, home_b)]
            try:
                for link in links: link.symlink_to(target)
            except OSError as exc:
                pipe.close(); events['crash_pipe'].close(); results.close()
                if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP): raise
                self.skipTest(f'file symlink unavailable: {exc}')
            a = ctx.Process(target=concurrent_install, args=(str(home_a), str(first), 'A', events, results, 'crash'))
            b = ctx.Process(target=concurrent_install, args=(str(home_b), str(second), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_receipt_lock'].wait(10))
                b.join(1)
                self.assertTrue(b.is_alive())
                a.terminate(); a.join(10)
                b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual(results.get(timeout=3), ('B', 'ok'))
                self.assertTrue(all(link.is_symlink() for link in links))
                entries = json.loads(target.read_text())['destinations']
                self.assertEqual(entries[destination_key(dest)]['sha256'], hashlib.sha256(dest.read_bytes()).hexdigest())
                self.assertEqual(entries[destination_key(second / name)]['sha256'], hashlib.sha256((second / name).read_bytes()).hexdigest())
            finally:
                pipe.close(); events['crash_pipe'].close()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    @unittest.skipIf(os.name == 'nt', 'POSIX nonblocking probe')
    def test_shared_receipt_nonblocking_probe_and_progress(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'home'
            a = ctx.Process(target=probe_install, args=(str(home), str(root / 'a'), 'A', events, results, 'first'))
            b = ctx.Process(target=probe_install, args=(str(home), str(root / 'b'), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertEqual(results.get(timeout=10), ('probe', 'blocked'))
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual(sorted(results.get(timeout=3) for _ in range(2)), [('A', 'ok'), ('B', 'ok')])
                self.assertEqual(len(json.loads((home / 'axurion-opencode.json').read_text())['destinations']), 2)
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_same_home_different_destinations_serialize_receipt(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, first, second = root / 'home', root / 'a', root / 'b'
            a = ctx.Process(target=concurrent_install, args=(str(home), str(first), 'A', events, results, 'first'))
            b = ctx.Process(target=concurrent_install, args=(str(home), str(second), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_receipt_lock'].wait(10))
                b.join(1)
                blocked = b.is_alive()
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                self.assertEqual(sorted(results.get(timeout=3) for _ in range(2)), [('A', 'ok'), ('B', 'ok')])
                receipt = json.loads((home / 'axurion-opencode.json').read_text())
                name = 'axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode'
                for path in (first / name, second / name):
                    self.assertEqual(receipt['destinations'][destination_key(path)]['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertTrue(blocked, 'different destinations must serialize shared home')
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_concurrent_installs_leave_matching_receipt(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, bindir = root / 'home', root / 'bin'
            home.mkdir(); bindir.mkdir()
            dest = bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
            dest.write_bytes(b'old')
            (home / 'axurion-opencode.json').write_text(json.dumps({'sha256': hashlib.sha256(b'old').hexdigest()}))
            a = ctx.Process(target=concurrent_install, args=(str(home), str(bindir), 'A', events, results, True))
            b = ctx.Process(target=concurrent_install, args=(str(home), str(bindir), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10), 'A did not reach final receipt')
                b.start()
                self.assertTrue(events['B_receipt_lock'].wait(10), 'B did not start')
                # Without a lock B completes while A is paused; with a lock it
                # waits until A's whole transaction finishes.
                b.join(1)
                blocked = b.is_alive()
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                outcomes = sorted([results.get(timeout=3), results.get(timeout=3)])
                self.assertEqual(outcomes, [('A', 'ok'), ('B', 'ok')])
                receipt = json.loads((home / 'axurion-opencode.json').read_text())
                self.assertEqual(receipt['destinations'][destination_key(dest)]['sha256'], hashlib.sha256(dest.read_bytes()).hexdigest())
                self.assertTrue(blocked, 'B completed while A transaction was paused')
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_distinct_homes_share_lock_and_refuse_incompatible_receipt(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home_a, home_b, bindir = root / 'a', root / 'b', root / 'bin'
            home_a.mkdir(); home_b.mkdir(); bindir.mkdir()
            dest = bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
            dest.write_bytes(b'old')
            old = json.dumps({'sha256': hashlib.sha256(b'old').hexdigest()})
            (home_a / 'axurion-opencode.json').write_text(old)
            (home_b / 'axurion-opencode.json').write_text(old)
            a = ctx.Process(target=concurrent_install, args=(str(home_a), str(bindir), 'A', events, results, True))
            alias = root / 'bin-alias'
            if os.name == 'nt':
                alias = bindir
            else:
                alias.symlink_to(bindir, target_is_directory=True)
            b = ctx.Process(target=concurrent_install, args=(str(home_b), str(alias), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_dest_lock'].wait(10))
                b.join(1)
                blocked = b.is_alive()
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                outcomes = dict(results.get(timeout=3) for _ in range(2))
                self.assertEqual(outcomes['A'], 'ok')
                self.assertIn('Executável existente foi alterado', outcomes['B'])
                self.assertTrue(blocked)
                self.assertEqual(dest.read_bytes(), b'synthetic-A')
                self.assertEqual((home_b / 'axurion-opencode.json').read_text(), old)
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_first_install_does_not_overwrite_newly_managed_binary_from_other_home(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home_a, home_b, bindir = root / 'a', root / 'b', root / 'bin'
            a = ctx.Process(target=concurrent_install, args=(str(home_a), str(bindir), 'A', events, results, 'first'))
            b = ctx.Process(target=concurrent_install, args=(str(home_b), str(bindir), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_dest_lock'].wait(10))
                b.join(1)
                blocked = b.is_alive()
                events['release'].set()
                a.join(15); b.join(15)
                self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
                outcomes = dict(results.get(timeout=3) for _ in range(2))
                self.assertEqual(outcomes['A'], 'ok')
                self.assertIn('Executável existente não gerenciado', outcomes['B'])
                self.assertTrue(blocked)
                dest = bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
                self.assertEqual(dest.read_bytes(), b'synthetic-A')
                self.assertFalse((home_b / 'axurion-opencode.json').exists())
            finally:
                events['release'].set()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()

    def test_process_death_releases_lock_and_pending_receipt_recovers(self):
        ctx = multiprocessing.get_context('spawn')
        events = {name: ctx.Event() for name in ('paused', 'release', 'A_receipt_lock', 'B_receipt_lock', 'A_dest_lock', 'B_dest_lock')}
        events['crash_pipe'], pipe = ctx.Pipe(duplex=False)
        results = ctx.Queue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, bindir = root / 'home', root / 'bin'
            home.mkdir(); bindir.mkdir()
            dest = bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
            dest.write_bytes(b'old')
            (home / 'axurion-opencode.json').write_text(json.dumps({'sha256': hashlib.sha256(b'old').hexdigest()}))
            a = ctx.Process(target=concurrent_install, args=(str(home), str(bindir), 'A', events, results, 'crash'))
            b = ctx.Process(target=concurrent_install, args=(str(home), str(bindir), 'B', events, results, False))
            try:
                a.start()
                self.assertTrue(events['paused'].wait(10))
                b.start()
                self.assertTrue(events['B_receipt_lock'].wait(10))
                b.join(1)
                self.assertTrue(b.is_alive())
                a.terminate(); a.join(10)
                self.assertFalse(a.is_alive())
                b.join(15)
                self.assertFalse(b.is_alive(), 'lock was not released after process death')
                self.assertEqual(results.get(timeout=3), ('B', 'ok'))
                receipt = json.loads((home / 'axurion-opencode.json').read_text())
                self.assertEqual(dest.read_bytes(), b'synthetic-B')
                self.assertEqual(receipt['destinations'][destination_key(dest)]['sha256'], hashlib.sha256(dest.read_bytes()).hexdigest())
            finally:
                pipe.close()
                events['crash_pipe'].close()
                for process in (a, b):
                    if process.is_alive(): process.terminate()
                    if process.pid: process.join(5)
                results.close()


class RedirectTests(unittest.TestCase):
    def test_https_redirect_to_http_is_blocked_before_http_request(self):
        requests = []
        class FakeHTTPS(urllib.request.HTTPSHandler):
            def https_open(self, request):
                requests.append(request.full_url)
                headers = Message()
                headers['Location'] = 'http://example.test/unsafe'
                response = urllib.request.addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
                response.msg = 'Found'
                return response
        class FakeHTTP(urllib.request.HTTPHandler):
            def http_open(self, request):
                requests.append(request.full_url)
                response = urllib.request.addinfourl(io.BytesIO(b'unsafe'), Message(), request.full_url, 200)
                response.msg = 'OK'
                return response
        build = urllib.request.build_opener
        opener = build(FakeHTTPS(), FakeHTTP())
        with patch.object(urllib.request, '_opener', opener), patch.object(urllib.request, 'build_opener', side_effect=lambda *handlers: build(*handlers, FakeHTTPS(), FakeHTTP())):
            with self.assertRaises((ValueError, urllib.error.URLError)):
                installer.fetch('https://example.test/start', 100)
        self.assertEqual(requests, ['https://example.test/start'])
