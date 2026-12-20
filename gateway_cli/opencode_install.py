"""Install official OpenCode without overwriting an existing installation."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

REPO = 'https://github.com/anomalyco/opencode/releases/download/'
API = 'https://api.github.com/repos/anomalyco/opencode/releases/latest'
TAG = re.compile(r'v(2)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z')
LIMIT = 512 * 1024 * 1024


def fetch(url, limit):
    request = urllib.request.Request(url, headers={'User-Agent': 'Axurion-Gateway-CLI'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit: raise ValueError('Arquivo da release excede o limite.')
    return data


def latest():
    release = json.loads(fetch(API, 2_000_000))
    if release.get('draft') or release.get('prerelease') or not TAG.fullmatch(release.get('tag_name', '')):
        raise ValueError('Release estável do OpenCode v2 indisponível.')
    return release


def target():
    system = platform.system().lower()
    system = {'darwin': 'darwin', 'linux': 'linux', 'windows': 'windows'}.get(system)
    arch = {'arm64': 'arm64', 'aarch64': 'arm64', 'x86_64': 'x64', 'amd64': 'x64'}.get(platform.machine().lower())
    if not system or not arch: raise ValueError('Plataforma não suportada pela release OpenCode.')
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
    platform_id = target()
    extension = 'tar.gz' if platform_id.startswith('linux-') else 'zip'
    name = f'opencode-{platform_id}.{extension}'
    asset = next((a for a in release['assets'] if a['name'] == name), {})
    checksum = asset.get('digest') or ''
    if not re.fullmatch('sha256:[a-f0-9]{64}', checksum):
        raise ValueError(f'OpenCode sem binário com SHA-256 para {platform_id}.')
    archive = fetch(REPO + tag + '/' + name, LIMIT)
    if hashlib.sha256(archive).hexdigest() != checksum[7:]:
        raise ValueError('SHA-256 inválido; instalação interrompida.')
    binary = 'opencode.exe' if target().startswith('windows-') else 'opencode'
    if name.endswith('.zip'):
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            if z.namelist().count(binary) != 1: raise ValueError('Conteúdo inesperado no arquivo.')
            if z.getinfo(binary).file_size > LIMIT: raise ValueError('Binário excede o limite.')
            data = z.read(binary)
    else:
        with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as t:
            members = t.getmembers()
            if sum(m.name == binary for m in members) != 1 or not t.getmember(binary).isfile(): raise ValueError('Conteúdo inesperado no arquivo.')
            member = t.getmember(binary)
            if member.size > LIMIT: raise ValueError('Binário excede o limite.')
            data = t.extractfile(member).read()
    bindir.mkdir(parents=True, exist_ok=True)
    dest = bindir / binary
    receipt = home / 'opencode.json'
    if dest.exists():
        try: previous = json.loads(receipt.read_text())
        except (OSError, ValueError): raise ValueError(f'Executável existente não gerenciado: {dest}') from None
        if previous.get('sha256') != hashlib.sha256(dest.read_bytes()).hexdigest(): raise ValueError(f'Executável existente foi alterado: {dest}')
    with tempfile.TemporaryDirectory(dir=bindir) as directory:
        candidate = Path(directory) / dest.name
        candidate.write_bytes(data)
        candidate.chmod(0o755)
        result = subprocess.run([str(candidate), '--version'], capture_output=True, text=True, timeout=15)
        if result.returncode or result.stdout.strip() != 'opencode v' + tag.removeprefix('v'):
            raise ValueError('O binário baixado não passou na verificação de versão.')
        home.mkdir(parents=True, exist_ok=True)
        os.replace(candidate, dest)
    receipt.write_text(json.dumps({'tag': tag, 'sha256': hashlib.sha256(data).hexdigest()}) + '\n')
    return dest, tag
