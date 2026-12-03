"""Install the fork CLI without changing the upstream OpenCode installation."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import random
import stat
import time
import subprocess
import tarfile
import tempfile
import urllib.request
from urllib.parse import urlsplit
import zipfile

REPO = 'https://github.com/AxurionIT/axurion-opencode/releases/download/'
API = 'https://api.github.com/repos/AxurionIT/axurion-opencode/releases?per_page=100'
TAG = re.compile(r'axurion-v(2)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z')
LIMIT = 512 * 1024 * 1024


class _HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme.lower() != 'https':
            raise ValueError('Redirecionamento da release deve usar HTTPS.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit):
    if urlsplit(url).scheme.lower() != 'https': raise ValueError('URL da release deve usar HTTPS.')
    request = urllib.request.Request(url, headers={'User-Agent': 'Axurion-Gateway-CLI'})
    with urllib.request.build_opener(_HttpsRedirect()).open(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit: raise ValueError('Arquivo da release excede o limite.')
    return data


def latest():
    releases = json.loads(fetch(API, 2_000_000))
    choices = [(tuple(map(int, match.groups())), item) for item in releases
               if isinstance(item, dict) and not item.get('draft') and not item.get('prerelease')
               and (match := TAG.fullmatch(item.get('tag_name', '')))]
    if not choices: raise ValueError('Nenhuma release estável Axurion OpenCode disponível.')
    return max(choices, key=lambda item: item[0])[1]


def target():
    system = platform.system().lower()
    system = {'darwin': 'darwin', 'linux': 'linux', 'windows': 'windows'}.get(system)
    arch = {'arm64': 'arm64', 'aarch64': 'arm64', 'x86_64': 'x64', 'amd64': 'x64'}.get(platform.machine().lower())
    if not system or not arch: raise ValueError('Plataforma não suportada pela release Axurion.')
    # Do not silently install a glibc build on a musl system.
    libc_name = platform.libc_ver()[0].lower() if system == 'linux' else ''
    if system == 'linux' and not libc_name:
        if list(Path('/lib').glob('ld-musl-*.so.1')): libc_name = 'musl'
        else: raise ValueError('Não foi possível identificar a libc (glibc ou musl) desta máquina.')
    if system == 'linux' and libc_name not in ('glibc', 'musl'):
        raise ValueError(f'Libc não suportada: {libc_name}')
    libc = '-musl' if libc_name == 'musl' else ''
    return f'{system}-{arch}{"-baseline" if arch == "x64" else ""}{libc}'


def install(home, bindir):
    release = latest()
    tag = release['tag_name']
    name = f'axurion-opencode-{target()}.{ "tar.gz" if target().startswith("linux-") else "zip" }'
    assets = {a['name'] for a in release.get('assets', [])}
    if not {name, 'SHA256SUMS'} <= assets: raise ValueError('Release sem binário ou SHA256SUMS para esta plataforma.')
    base = REPO + tag + '/'
    checksums = fetch(base + 'SHA256SUMS', 8192).decode('ascii').splitlines()
    expected = [match.group(1).lower() for line in checksums
                if (match := re.fullmatch(r'([0-9a-fA-F]{64}) [ *](.+)', line)) and match.group(2) == name]
    if len(expected) != 1: raise ValueError('Checksum ausente ou inválido.')
    archive = fetch(base + name, LIMIT)
    if hashlib.sha256(archive).hexdigest() != expected[0]: raise ValueError('SHA-256 inválido; instalação interrompida.')
    binary = 'opencode.exe' if target().startswith('windows-') else 'opencode'
    if name.endswith('.zip'):
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            if sorted(z.namelist()) != sorted([binary, 'LICENSE']): raise ValueError('Conteúdo inesperado no arquivo.')
            if z.getinfo(binary).file_size > LIMIT: raise ValueError('Binário excede o limite.')
            data = z.read(binary)
    else:
        with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as t:
            members = t.getmembers()
            if sorted(m.name for m in members) != sorted([binary, 'LICENSE']) or not all(m.isfile() for m in members): raise ValueError('Conteúdo inesperado no arquivo.')
            member = t.getmember(binary)
            if member.size > LIMIT: raise ValueError('Binário excede o limite.')
            data = t.extractfile(member).read()
    bindir.mkdir(parents=True, exist_ok=True)
    dest = bindir / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
    home.mkdir(parents=True, exist_ok=True)
    receipt = home / 'axurion-opencode.json'
    receipt_target = _receipt_target(receipt)
    paths = (receipt_target, dest.parent.resolve() / dest.name, _lock_path(receipt_target), _lock_path(dest))
    _check_collisions(paths)
    lock_paths = tuple(os.path.normcase(str(path.resolve())) for path in paths[2:])
    with _lock_pair(receipt_target, dest):
        if _receipt_target(receipt) != receipt_target:
            raise ValueError(f'Alvo do recibo foi alterado: {receipt}')
        if tuple(os.path.normcase(str(_lock_path(path).resolve())) for path in (receipt_target, dest)) != lock_paths:
            raise ValueError(f'Lock foi alterado: {receipt}')
        _check_collisions(paths)
        return _publish(home, bindir, dest, receipt_target, data, tag)


def _check_collisions(paths):
    for index, first in enumerate(paths):
        for second in paths[index + 1:]:
            try:
                if os.path.normcase(str(first.resolve())) == os.path.normcase(str(second.resolve())) or (first.exists() and second.exists() and first.samefile(second)):
                    raise ValueError(f'Colisão entre recibo, executável ou lock: {first} / {second}')
            except (OSError, RuntimeError):
                raise ValueError(f'Não foi possível verificar colisão de lock: {first} / {second}') from None


def _receipt_target(receipt):
    try:
        if receipt.is_symlink():
            target = receipt.resolve(strict=True)
        else:
            target = receipt.parent.resolve(strict=True) / receipt.name
        try:
            info = target.stat()
        except FileNotFoundError:
            return target
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f'Alvo do recibo não suportado: {receipt}')
        return target
    except (OSError, RuntimeError):
        raise ValueError(f'Alvo do recibo inválido: {receipt}') from None


def _publish(home, bindir, dest, receipt, data, tag):
    try:
        stored = json.loads(receipt.read_text())
    except FileNotFoundError:
        stored = {'version': 2, 'destinations': {}}
    except (OSError, ValueError):
        raise ValueError(f'Recibo inválido: {receipt}') from None
    if isinstance(stored, dict) and 'version' not in stored and isinstance(stored.get('sha256'), str):
        state = {'version': 2, 'destinations': {}, 'legacy': stored}
    elif isinstance(stored, dict) and stored.get('version') == 2 and isinstance(stored.get('destinations'), dict):
        state = stored
    else:
        raise ValueError(f'Recibo inválido: {receipt}')
    matches = []
    for registered in state['destinations']:
        path = Path(registered)
        try:
            if not path.parent.samefile(dest.parent):
                continue
            if path.name != dest.name:
                if path.name.casefold() != dest.name.casefold() or not path.exists() or not dest.exists() or not path.samefile(dest):
                    continue
                names = {entry.name for entry in dest.parent.iterdir()}
                if path.name in names and dest.name in names:
                    continue
            matches.append(registered)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            raise ValueError(f'Não foi possível verificar destino registrado: {registered}') from None
    if len(matches) > 1:
        raise ValueError(f'Destino ambíguo no recibo: {dest}')
    key = matches[0] if matches else str(dest.parent.resolve() / dest.name)
    previous = state['destinations'].get(key)
    if key in state['destinations'] and not isinstance(previous, dict):
        raise ValueError(f'Recibo inválido: {receipt}')
    previous_digest = None
    if dest.is_symlink():
        raise ValueError(f'Executável existente é um link simbólico: {dest}')
    if dest.exists():
        previous_digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        legacy = state.get('legacy') if previous is None else None
        if previous is None and legacy is None:
            raise ValueError(f'Executável existente não gerenciado: {dest}')
        previous = previous if previous is not None else legacy
        if not isinstance(previous, dict) or previous_digest not in (previous.get('sha256'), previous.get('previous_sha256')):
            raise ValueError(f'Executável existente foi alterado: {dest}')
        if legacy is not None:
            del state['legacy']
    with tempfile.TemporaryDirectory(dir=bindir) as directory:
        if os.name != 'nt':
            os.chmod(directory, 0o700)
        candidate = Path(directory) / dest.name
        candidate.write_bytes(data)
        candidate.chmod(0o755)
        result = subprocess.run([str(candidate), '--version'], capture_output=True, text=True, timeout=15)
        if result.returncode or result.stdout.strip() != 'opencode v' + tag.removeprefix('axurion-v'):
            raise ValueError('O binário baixado não passou na verificação de versão.')
        home.mkdir(parents=True, exist_ok=True)
        current = {**(previous if isinstance(previous, dict) else {}), 'tag': tag, 'sha256': hashlib.sha256(data).hexdigest()}
        current.pop('previous_sha256', None)
        # Publish both permitted hashes first so interruption on either side of
        # the executable replacement leaves a recoverable managed installation.
        pending = {**current, 'previous_sha256': previous_digest} if previous_digest else current
        state['destinations'][key] = pending
        _write_receipt(receipt, state)
        os.replace(candidate, dest)
        if previous_digest:
            state['destinations'][key] = current
            _write_receipt(receipt, state)
    return dest, tag


def _lock_path(dest):
    # Resolve the directory, not the executable: replacing a symlink changes
    # the directory entry, not its target. Never unlink the shared lock file.
    return dest.parent.resolve() / ('.' + dest.name + '.lock')


@contextmanager
def _lock_pair(first, second):
    deadline = time.monotonic() + 60
    while True:
        with _destination_lock(first, blocking=False) as acquired:
            if acquired:
                with _destination_lock(second, blocking=False) as acquired:
                    if acquired:
                        yield
                        return
        if time.monotonic() >= deadline:
            raise TimeoutError('Tempo esgotado aguardando locks da instalação.')
        time.sleep(random.uniform(0.01, 0.05))


@contextmanager
def _destination_lock(dest, blocking=True):
    path = _lock_path(dest)
    if os.name == 'nt':
        file = path.open('a+b')
    else:
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            fd = os.open(path, os.O_RDWR)
        else:
            try:
                os.fchmod(fd, 0o600)
            except BaseException:
                os.close(fd)
                raise
        file = os.fdopen(fd, 'a+b')
    with file:
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            import msvcrt
            class Overlapped(ctypes.Structure):
                _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                            ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD),
                            ('hEvent', wintypes.HANDLE)]
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
            kernel.LockFileEx.restype = wintypes.BOOL
            kernel.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
            kernel.UnlockFileEx.restype = wintypes.BOOL
            handle = msvcrt.get_osfhandle(file.fileno())
            overlapped = Overlapped()
            if not kernel.LockFileEx(handle, 2 | (0 if blocking else 1), 0, 1, 0, ctypes.byref(overlapped)):
                error = ctypes.get_last_error()
                if not blocking and error == 33:
                    yield False
                    return
                raise ctypes.WinError(error)
            try:
                yield True
            finally:
                if not kernel.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped)):
                    raise ctypes.WinError(ctypes.get_last_error())
        else:
            import fcntl
            try:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def _darwin_acl(fd):
    import ctypes
    import errno
    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_get_fd_np.argtypes = [ctypes.c_int, ctypes.c_int]
    libc.acl_get_fd_np.restype = ctypes.c_void_p
    libc.acl_to_text.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ssize_t)]
    libc.acl_to_text.restype = ctypes.c_void_p
    libc.acl_free.argtypes = [ctypes.c_void_p]
    libc.acl_free.restype = ctypes.c_int
    acl = libc.acl_get_fd_np(fd, 0x100)  # ACL_TYPE_EXTENDED
    if not acl:
        error = ctypes.get_errno()
        # Darwin returns ENOENT on a valid descriptor when no extended ACL exists.
        if error == errno.ENOENT:
            return None
        raise OSError(error, 'Não foi possível verificar ACL do recibo')
    try:
        length = ctypes.c_ssize_t()
        text = libc.acl_to_text(acl, ctypes.byref(length))
        if not text:
            raise OSError(ctypes.get_errno(), 'Não foi possível verificar ACL do recibo')
        try:
            return ctypes.string_at(text, length.value)
        finally:
            libc.acl_free(text)
    finally:
        libc.acl_free(acl)


def _linux_xattrs(fd):
    import errno
    try:
        names = os.listxattr(fd)
    except OSError as exc:
        if exc.errno == errno.ENOTSUP:
            return {}
        raise
    return {name: os.getxattr(fd, name) for name in names}


def _write_receipt(receipt, value):
    try:
        info = receipt.stat()
    except FileNotFoundError:
        info = None
    system = platform.system()
    # Windows inherits the temporary file's security: owner, DACL, alternate
    # streams and privacy of an existing receipt are not preserved or verified.
    if system not in ('Darwin', 'Linux', 'Windows'):
        raise ValueError(f'Preservação segura dos metadados do recibo não suportada nesta plataforma: {receipt}')
    output = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=receipt.parent, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            if system != 'Windows':
                # A restrictive umask can remove owner permissions; never accept
                # group or other access, and restore owner access before writing.
                mode = stat.S_IMODE(os.fstat(output.fileno()).st_mode)
                if mode & 0o7077:
                    raise ValueError(f'Modo impede gravação privada do recibo: {receipt}')
                if mode != 0o600:
                    os.fchmod(output.fileno(), 0o600)
                    if stat.S_IMODE(os.fstat(output.fileno()).st_mode) != 0o600:
                        raise ValueError(f'Modo impede gravação privada do recibo: {receipt}')
            if system == 'Darwin' and _darwin_acl(output.fileno()) is not None:
                raise ValueError(f'ACL herdada impede gravação segura do recibo: {receipt}')
            if system == 'Linux' and 'system.posix_acl_access' in _linux_xattrs(output.fileno()):
                os.removexattr(output.fileno(), 'system.posix_acl_access')
                if 'system.posix_acl_access' in _linux_xattrs(output.fileno()) or stat.S_IMODE(os.fstat(output.fileno()).st_mode) != 0o600:
                    raise ValueError(f'ACL herdada impede gravação segura do recibo: {receipt}')
            output.write(json.dumps(value) + '\n')
            output.flush()
            if info is not None and system == 'Linux':
                with receipt.open('rb') as source:
                    source_info = os.fstat(source.fileno())
                    attrs = _linux_xattrs(source.fileno())
                    current = os.fstat(output.fileno())
                    if (current.st_uid, current.st_gid) != (source_info.st_uid, source_info.st_gid):
                        os.fchown(output.fileno(), source_info.st_uid, source_info.st_gid)
                    os.fchmod(output.fileno(), stat.S_IMODE(source_info.st_mode))
                    for name in _linux_xattrs(output.fileno()):
                        if name not in attrs:
                            os.removexattr(output.fileno(), name)
                    for name, value in attrs.items():
                        os.setxattr(output.fileno(), name, value)
                    copied = os.fstat(output.fileno())
                    copied_attrs = _linux_xattrs(output.fileno())
                    if (copied.st_uid, copied.st_gid, stat.S_IMODE(copied.st_mode), copied_attrs) != (source_info.st_uid, source_info.st_gid, stat.S_IMODE(source_info.st_mode), attrs):
                        raise ValueError(f'Não foi possível preservar metadados do recibo: {receipt}')
            elif info is not None and system == 'Darwin':
                mtime = os.fstat(output.fileno()).st_mtime_ns
                import ctypes
                libc = ctypes.CDLL(None, use_errno=True)
                copyfile = libc.copyfile
                copyfile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
                copyfile.restype = ctypes.c_int
                if copyfile(os.fsencode(receipt), os.fsencode(temporary), None, 7) != 0:
                    raise OSError(ctypes.get_errno(), 'Não foi possível preservar metadados do recibo')
                os.utime(output.fileno(), ns=(os.fstat(output.fileno()).st_atime_ns, mtime))
                copied = temporary.stat()
                if (copied.st_uid, copied.st_gid, stat.S_IMODE(copied.st_mode), copied.st_flags) != (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_flags):
                    raise ValueError(f'Não foi possível preservar proprietário, grupo, modo ou flags do recibo: {receipt}')
                with receipt.open('rb') as source:
                    if _darwin_acl(source.fileno()) != _darwin_acl(output.fileno()):
                        raise ValueError(f'Não foi possível preservar ACL do recibo: {receipt}')
            elif system == 'Darwin' and _darwin_acl(output.fileno()) is not None:
                raise ValueError(f'ACL impede criação privada do recibo: {receipt}')
            os.fsync(output.fileno())
        os.replace(temporary, receipt)
    finally:
        temporary.unlink(missing_ok=True)
