"""Install a pinned, self-contained Orchestrator Kit ZIP without external tools.

The pinned archive is verified on every invocation, including reuse. Existing
version directories are never modified or removed.
"""

from dataclasses import dataclass
import ctypes
import errno
import hashlib
import os
import platform
import sys
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile


@dataclass(frozen=True)
class Artifact:
    version: str
    url: str
    sha256: str


# Temporary fork artifact; replace this single reference when upstream publishes a compatible package.
RELEASE = Artifact(
    "m9-3b77ccfb",
    "https://github.com/korefs/opencode-orchestrator-kit/releases/download/m9-3b77ccfb/opencode-orchestrator-kit-3b77ccfb.zip",
    "e4739ff6b5cc82644329f0e96efeedd93f9020ccaa9c52b5951fd1c24b11a994",
)

MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_EXTRACTED = 256 * 1024 * 1024
MAX_FILES = 4096
TIMEOUT = 30


class InstallError(ValueError):
    """The release could not be safely installed."""


class _HttpsRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme.lower() != "https":
            raise InstallError("Release redirects must use HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def install(root: Path, artifact: Artifact | None = None) -> Path:
    """Install the pinned ZIP into root/version and return that directory.

    Existing versions are reused only when every managed file matches the
    independently pinned archive, with no extra files or directories. A damaged
    or conflicting installation fails without modifying it.
    """
    artifact = artifact if artifact is not None else RELEASE
    if artifact is None:
        raise InstallError("Orchestrator Kit release artifact is not configured")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", artifact.version) or artifact.version in {".", ".."}:
        raise InstallError("Invalid artifact version")
    url = urlsplit(artifact.url)
    if url.scheme.lower() != "https" or not url.netloc or url.username or url.password:
        raise InstallError("Release URL must be HTTPS without credentials")
    if not re.fullmatch(r"[0-9a-f]{64}", artifact.sha256):
        raise InstallError("Invalid pinned SHA-256")

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / artifact.version
    with tempfile.TemporaryDirectory(prefix=".orchestrator-kit-", dir=root) as tmp:
        archive = Path(tmp) / "artifact.zip"
        stage = Path(tmp) / "stage"
        stage.mkdir()
        existing = target.exists() or target.is_symlink()
        if existing:
            if target.is_symlink() or not target.is_dir():
                raise InstallError(f"Conflicting install destination: {target}")
            cached = target / ".orchestrator-kit.zip"
            if cached.is_symlink() or not cached.is_file():
                raise InstallError(f"Verified archive cache missing at {cached}; move the existing installation aside before reinstalling")
            try:
                with cached.open("rb") as source, archive.open("wb") as output:
                    _copy_verified(source, output, artifact.sha256)
            except OSError as exc:
                raise InstallError(f"Cannot read archive cache: {exc}") from exc
        else:
            try:
                request = Request(artifact.url, headers={"User-Agent": "gateway-cli"})
                with build_opener(_HttpsRedirect()).open(request, timeout=TIMEOUT) as response, archive.open("wb") as output:
                    _copy_verified(response, output, artifact.sha256)
            except (OSError, URLError) as exc:
                raise InstallError(f"Artifact download failed: {exc}") from exc
        try:
            with zipfile.ZipFile(archive) as bundle:
                _extract(bundle, stage)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
            raise InstallError(f"Invalid artifact archive: {exc}") from exc
        if not (stage / "plugin").is_dir():
            raise InstallError("Artifact is missing the plugin directory")
        if not (stage / "plugin" / "package.json").is_file():
            raise InstallError("Artifact is missing plugin/package.json")
        cached = stage / ".orchestrator-kit.zip"
        if cached.exists() or cached.is_symlink():
            raise InstallError("Artifact uses reserved archive cache path")
        shutil.copyfile(archive, cached)
        if target.exists() or target.is_symlink():
            _verify(stage, target)
            return target
        try:
            _publish(stage, target)
        except (FileExistsError, InstallError):
            # Another installer may have published the same verified version.
            if not target.exists() and not target.is_symlink():
                raise
            _verify(stage, target)
    return target


def _copy_verified(source, output, sha256: str) -> None:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(64 * 1024):
        size += len(chunk)
        if size > MAX_DOWNLOAD:
            raise InstallError("Artifact exceeds download limit")
        digest.update(chunk)
        output.write(chunk)
    if digest.hexdigest() != sha256:
        raise InstallError("Artifact SHA-256 mismatch; existing files were not changed")


def _verify(stage: Path, target: Path) -> None:
    if target.is_symlink() or not target.is_dir():
        raise InstallError(f"Conflicting install destination: {target}")
    expected_paths = {path.relative_to(stage) for path in stage.rglob("*")}
    for actual in target.rglob("*"):
        if actual.relative_to(target) not in expected_paths:
            raise InstallError(f"Unexpected path in managed installation: {actual}")
    for expected in stage.rglob("*"):
        actual = target / expected.relative_to(stage)
        if actual.is_symlink():
            raise InstallError(f"Managed path is a symlink: {actual}")
        if expected.is_dir():
            if not actual.is_dir():
                raise InstallError(f"Missing managed directory: {actual}")
            continue
        if not actual.is_file():
            raise InstallError(f"Missing managed file: {actual}")
        if os.name != "nt" and bool(expected.stat().st_mode & 0o111) != bool(actual.stat().st_mode & 0o111):
            raise InstallError(f"Managed file permissions changed: {actual}")
        with expected.open("rb") as left, actual.open("rb") as right:
            while True:
                chunk = left.read(64 * 1024)
                if chunk != right.read(64 * 1024):
                    raise InstallError(f"Managed file differs from release: {actual}")
                if not chunk:
                    break


def _publish(stage: Path, target: Path) -> None:
    # POSIX rename may overwrite an empty directory. Use the platform's
    # no-replace primitive so concurrent installs cannot clobber user files.
    if os.name == "nt":
        os.rename(stage, target)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(stage), os.fsencode(target), 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        if hasattr(libc, "renameat2"):
            rename = libc.renameat2
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            result = rename(-100, os.fsencode(stage), -100, os.fsencode(target), 1)  # RENAME_NOREPLACE
        else:
            # musl may not export renameat2; use the Linux syscall on supported ABIs.
            number = {"x86_64": 316, "amd64": 316, "aarch64": 276, "arm64": 276}.get(platform.machine().lower())
            if number is None or not hasattr(libc, "syscall"):
                raise InstallError("Atomic no-replace installation is not supported on this platform")
            result = libc.syscall(ctypes.c_long(number), ctypes.c_int(-100), ctypes.c_char_p(os.fsencode(stage)),
                                  ctypes.c_int(-100), ctypes.c_char_p(os.fsencode(target)), ctypes.c_uint(1))
    else:
        raise InstallError("Atomic no-replace installation is not supported on this platform")
    if result:
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise InstallError(f"Install destination already exists: {target}")
        raise OSError(error, os.strerror(error), str(target))


def _extract(bundle: zipfile.ZipFile, stage: Path) -> None:
    entries = bundle.infolist()
    if not entries or len(entries) > MAX_FILES:
        raise InstallError("Invalid number of archive entries")
    names = set()
    total = 0
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        # orig_filename retains backslashes that zipfile normalizes on Windows.
        # Reject Windows-special names too, so the same archive is safe on all platforms.
        parts = name.rstrip("/").split("/")
        if (not name or name.startswith("/") or "\\" in entry.orig_filename or
                any(part in {"", ".", ".."} or part.endswith((".", " ")) or
                    ":" in part or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", part)
                    for part in parts)):
            raise InstallError(f"Unsafe archive path: {name!r}")
        key = str(path).casefold()
        if key in names:
            raise InstallError(f"Duplicate archive path: {name!r}")
        names.add(key)
        mode = entry.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or (kind == stat.S_IFDIR) != entry.is_dir() and kind != 0:
            raise InstallError(f"Unsupported archive entry: {name!r}")
        if entry.flag_bits & 1:
            raise InstallError("Encrypted archive entries are not supported")
        total += entry.file_size
        if total > MAX_EXTRACTED:
            raise InstallError("Artifact exceeds extraction limit")
        dest = stage.joinpath(*path.parts)
        if entry.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with bundle.open(entry) as source, dest.open("xb") as output:
            shutil.copyfileobj(source, output, length=64 * 1024)
        if mode & 0o111:
            dest.chmod(0o755)
