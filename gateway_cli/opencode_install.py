"""Install the fork CLI without changing the upstream OpenCode installation."""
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

REPO = 'https://github.com/AxurionIT/axurion-opencode/releases/download/'
API = 'https://api.github.com/repos/AxurionIT/axurion-opencode/releases?per_page=100'
TAG = re.compile(r'axurion-v(2)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z')
LIMIT = 512 * 1024 * 1024


def fetch(url, limit):
    request = urllib.request.Request(url, headers={'User-Agent': 'Axurion-Gateway-CLI'})
    with urllib.request.urlopen(request, timeout=60) as response:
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
    expected = [line.split('  ', 1)[0] for line in checksums if line.endswith('  ' + name)]
    if len(expected) != 1 or not re.fullmatch(r'[0-9a-f]{64}', expected[0]): raise ValueError('Checksum ausente ou inválido.')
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
    receipt = home / 'axurion-opencode.json'
    if dest.exists():
        try: previous = json.loads(receipt.read_text())
        except (OSError, ValueError): raise ValueError(f'Executável existente não gerenciado: {dest}') from None
        if previous.get('sha256') != hashlib.sha256(dest.read_bytes()).hexdigest(): raise ValueError(f'Executável existente foi alterado: {dest}')
    with tempfile.TemporaryDirectory(dir=bindir) as directory:
        candidate = Path(directory) / dest.name
        candidate.write_bytes(data)
        candidate.chmod(0o755)
        result = subprocess.run([str(candidate), '--version'], capture_output=True, text=True, timeout=15)
        if result.returncode or result.stdout.strip() != 'opencode v' + tag.removeprefix('axurion-v'):
            raise ValueError('O binário baixado não passou na verificação de versão.')
        home.mkdir(parents=True, exist_ok=True)
        os.replace(candidate, dest)
    receipt.write_text(json.dumps({'tag': tag, 'sha256': hashlib.sha256(data).hexdigest()}) + '\n')
    return dest, tag
