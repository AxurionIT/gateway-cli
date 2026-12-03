import concurrent.futures
import hashlib
import io
import errno
import os
import threading
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from gateway_cli import orchestrator_kit as kit


def archive(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in entries:
            if isinstance(name, str) and "\\" in name:
                # ZipInfo normalizes platform separators on Windows; preserve the raw ZIP name.
                info = zipfile.ZipInfo(name)
                info.filename = name
                name = info
            bundle.writestr(name, data)
    return output.getvalue()


class Response(io.BytesIO):
    pass


class Opener:
    def __init__(self, data):
        self.data = data

    def open(self, request, timeout):
        return Response(self.data)


class OrchestratorKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "kits"

    def install(self, data, digest=None):
        artifact = kit.Artifact("v1.2.3", "https://example.invalid/releases/v1.2.3/kit.zip", digest or hashlib.sha256(data).hexdigest())
        with patch.object(kit, "build_opener", return_value=Opener(data)):
            return kit.install(self.root, artifact)

    def test_unconfigured_fails_before_creating_directory(self):
        with patch.object(kit, 'RELEASE', None), self.assertRaises(kit.InstallError):
            kit.install(self.root)
        self.assertFalse(self.root.exists())

    def test_archive_without_plugin_directory_is_rejected(self):
        for index, entries in enumerate([[("bin/run", "hello")], [("plugin", "not a directory")]]):
            self.root = Path(self.tmp.name) / f"kits-{index}"
            with self.subTest(entries=entries):
                with self.assertRaisesRegex(kit.InstallError, "plugin"):
                    self.install(archive(entries))
                self.assertFalse((self.root / "v1.2.3").exists())

    def test_plugin_without_manifest_is_rejected(self):
        data = archive([("plugin/agents/default.md", "trusted")])
        with self.assertRaisesRegex(kit.InstallError, "package.json"):
            self.install(data)
        self.assertFalse((self.root / "v1.2.3").exists())

    def test_install_and_preserve_existing_files(self):
        self.root.mkdir()
        (self.root / "notes").write_text("keep")
        data = archive([("bin/run", "hello"), ("data/file", "world"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        result = self.install(data)
        self.assertEqual((result / "bin/run").read_text(), "hello")
        self.assertEqual((self.root / "notes").read_text(), "keep")
        artifact = kit.Artifact("v1.2.3", "https://example.invalid/releases/v1.2.3/kit.zip", hashlib.sha256(data).hexdigest())
        with patch.object(kit, "build_opener", side_effect=AssertionError("warm install must be offline")):
            self.assertEqual(kit.install(self.root, artifact), result)
        with self.assertRaises(kit.InstallError):
            self.install(archive([("other", "new")]))
        self.assertEqual((result / "bin/run").read_text(), "hello")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["notes", "v1.2.3"])

    def test_extra_plugin_assets_and_directories_are_rejected_without_removal(self):
        data = archive([("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        result = self.install(data)
        extra = result / "plugin/agents/injected.md"
        extra.write_text("untrusted agent")
        with self.assertRaisesRegex(kit.InstallError, "Unexpected path"):
            self.install(data)
        self.assertEqual(extra.read_text(), "untrusted agent")
        extra.unlink()
        directory = result / "plugin/agents/extra"
        directory.mkdir()
        with self.assertRaisesRegex(kit.InstallError, "Unexpected path"):
            self.install(data)
        self.assertTrue(directory.is_dir())
        self.assertEqual((result / "plugin/agents/default.md").read_text(), "trusted")

    def test_corruption_and_unmanaged_directory_are_not_modified(self):
        data = archive([("bin/run", "hello"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        result = self.install(data)
        (result / "bin/run").write_text("corrupt")
        with self.assertRaises(kit.InstallError):
            self.install(data)
        self.assertEqual((result / "bin/run").read_text(), "corrupt")
        (result / "bin/run").write_text("hello")
        (result / ".orchestrator-kit.zip").unlink()
        with patch.object(kit, "build_opener", side_effect=AssertionError("must not download")):
            with self.assertRaisesRegex(kit.InstallError, "move the existing installation aside"):
                self.install(data)
        self.assertFalse((result / ".orchestrator-kit.zip").exists())

    def test_managed_file_symlink_and_missing_file_are_rejected(self):
        data = archive([("bin/run", "hello"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        result = self.install(data)
        managed = result / "bin/run"
        managed.unlink()
        with self.assertRaises(kit.InstallError):
            self.install(data)
        outside = self.root / "outside"
        outside.write_text("hello")
        try:
            managed.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(kit.InstallError):
            self.install(data)
        self.assertEqual(outside.read_text(), "hello")

    def test_corrupt_cache_rejected_offline_without_modification(self):
        data = archive([("run", "hello"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        result = self.install(data)
        cached = result / ".orchestrator-kit.zip"
        cached.write_bytes(b"corrupt")
        with patch.object(kit, "build_opener", side_effect=AssertionError("must not download")):
            with self.assertRaisesRegex(kit.InstallError, "SHA-256 mismatch"):
                self.install(data)
        self.assertEqual(cached.read_bytes(), b"corrupt")
        self.assertEqual((result / "run").read_text(), "hello")

    def test_unmanaged_matching_content_without_cache_is_rejected(self):
        data = archive([("run", "hello"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        target = self.root / "v1.2.3"
        target.mkdir(parents=True)
        (target / "run").write_text("hello")
        with self.assertRaises(kit.InstallError):
            self.install(data)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["run"])

    def test_concurrent_installs_reuse_winner(self):
        data = archive([("bin/run", "hello"), ("plugin/agents/default.md", "trusted"), ("plugin/package.json", "{}")])
        barrier = threading.Barrier(2)
        original = kit._publish

        def publish(stage, target):
            barrier.wait(timeout=5)
            return original(stage, target)

        with patch.object(kit, "_publish", side_effect=publish):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(self.install, [data, data]))
        self.assertEqual(results[0], results[1])
        self.assertEqual((results[0] / "bin/run").read_text(), "hello")
        self.assertEqual([p.name for p in self.root.iterdir()], ["v1.2.3"])

    def test_bad_hash_and_limits_do_not_publish(self):
        data = archive([("file", "contents")])
        with self.assertRaises(kit.InstallError):
            self.install(data, "0" * 64)
        with patch.object(kit, "MAX_DOWNLOAD", 1), self.assertRaises(kit.InstallError):
            self.install(data)
        with patch.object(kit, "MAX_EXTRACTED", 1), self.assertRaises(kit.InstallError):
            self.install(data)
        with patch.object(kit, "MAX_FILES", 0), self.assertRaises(kit.InstallError):
            self.install(data)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unsafe_paths_and_links_are_rejected(self):
        link = zipfile.ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(io.BytesIO(archive([("a\\b", "x")]))) as bundle:
            entry = bundle.infolist()[0]
            self.assertEqual(entry.orig_filename, "a\\b")
            # Simulate ZipInfo's Windows normalization even when the test runs on POSIX.
            entry.filename = "a/b"
            with self.assertRaises(kit.InstallError):
                kit._extract(bundle, self.root)
        for entries in [[("../escape", "x")], [("/absolute", "x")], [("a\\b", "x")], [("NUL.txt", "x")], [("A", "x"), ("a", "y")], [(link, "target")]]:
            with self.subTest(entries=entries), self.assertRaises(kit.InstallError):
                self.install(archive(entries))
        self.assertFalse((self.root / "v1.2.3").exists())
        self.assertFalse((self.root.parent / "escape").exists())

    def test_invalid_metadata_and_corrupt_archive(self):
        for artifact in [kit.Artifact("../bad", "https://example.invalid/x", "0" * 64), kit.Artifact("v1", "http://example.invalid/x", "0" * 64), kit.Artifact("v1", "https://example.invalid/x", "pending")]:
            with self.subTest(artifact=artifact), self.assertRaises(kit.InstallError):
                kit.install(self.root, artifact)
        with self.assertRaises(kit.InstallError):
            self.install(b"not a zip")

    def test_linux_without_libc_renameat2_uses_exclusive_syscall(self):
        self.root.mkdir()
        source = self.root / "source"
        target = self.root / "target"
        source.mkdir()
        (source / "file").write_text("trusted")

        class Libc:
            def syscall(self, number, src_fd, src, dst_fd, dst, flags):
                self.assert_syscall_args(number, src_fd, src, dst_fd, dst, flags)
                if target.exists():
                    kit.ctypes.set_errno(errno.EEXIST)
                    return -1
                os.rename(os.fsdecode(src.value), os.fsdecode(dst.value))
                return 0

            def assert_syscall_args(self, number, src_fd, src, dst_fd, dst, flags):
                assert number.value == 276 and src_fd.value == -100 and dst_fd.value == -100 and flags.value == 1
                assert os.fsdecode(src.value) == str(source) and os.fsdecode(dst.value) == str(target)

        with patch.object(kit.sys, "platform", "linux"), patch("platform.machine", return_value="aarch64"), patch.object(kit.ctypes, "CDLL", return_value=Libc()):
            kit._publish(source, target)
            self.assertEqual((target / "file").read_text(), "trusted")
            source.mkdir()
            with self.assertRaises(kit.InstallError):
                kit._publish(source, target)
            self.assertEqual((target / "file").read_text(), "trusted")
            self.assertTrue(source.is_dir())

    @unittest.skipUnless(kit.sys.platform.startswith("linux"), "requires Linux syscall")
    def test_linux_syscall_fallback_preserves_existing_directory(self):
        libc = kit.ctypes.CDLL(None, use_errno=True)

        class LibcWithoutRenameat2:
            syscall = libc.syscall

        self.root.mkdir()
        source = self.root / "source"
        target = self.root / "target"
        source.mkdir()
        (source / "file").write_text("trusted")
        with patch.object(kit.ctypes, "CDLL", return_value=LibcWithoutRenameat2()):
            kit._publish(source, target)
            self.assertEqual((target / "file").read_text(), "trusted")
            source.mkdir()
            with self.assertRaises(kit.InstallError):
                kit._publish(source, target)
        self.assertTrue(source.is_dir())
        self.assertEqual((target / "file").read_text(), "trusted")

    def test_publish_never_replaces_existing_empty_directory(self):
        self.root.mkdir()
        source = self.root / "source"
        target = self.root / "target"
        source.mkdir()
        target.mkdir()
        with self.assertRaises((kit.InstallError, FileExistsError)):
            kit._publish(source, target)
        self.assertTrue(source.is_dir())
        self.assertTrue(target.is_dir())

    def test_reject_insecure_redirect(self):
        with self.assertRaises(kit.InstallError):
            kit._HttpsRedirect().redirect_request(None, None, 302, "", {}, "http://example.invalid/x")


if __name__ == "__main__":
    unittest.main()
