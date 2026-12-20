"""Manage only the Axurion CLI credential in OpenCode's native store."""
import json
import os
import re
import subprocess
import uuid


MIN_VERSION = (2, 6, 5)
LABEL = 'Axurion CLI'


def _auth(home, exe, *args, payload=None):
    # Never send a credential to a configured remote server or through argv.
    env = os.environ.copy()
    for name in ('AXURION_API_KEY', 'OPENCODE_AUTH_CONTENT', 'OPENCODE_CONFIG_CONTENT',
                 'OPENCODE_SERVER_URL'):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [exe, 'auth', *args, '--standalone'], cwd=home, env=env,
            input=json.dumps(payload) if payload is not None else '',
            capture_output=True, encoding='utf-8', errors='replace', timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('Não foi possível executar a autenticação local do OpenCode.') from None
    if result.returncode:
        # Output from an auth command may contain sensitive data.
        raise ValueError(f'Falha em opencode auth {args[0]}. Confira o OpenCode e repita a operação.')
    return result.stdout


def _credentials(home, exe):
    try:
        rows = json.loads(_auth(home, exe, 'list', '--format', 'json'))
    except json.JSONDecodeError:
        raise ValueError('Lista de credenciais do OpenCode inválida.') from None
    if not isinstance(rows, list):
        raise ValueError('Formato de autenticação do OpenCode incompatível.')
    try:
        return {entry['id']: entry.get('label') for row in rows if row['id'] == 'axurion'
                for entry in row['connections'] if entry['type'] == 'credential'}
    except (KeyError, TypeError):
        raise ValueError('Formato de autenticação do OpenCode incompatível.') from None


def _receipt(home):
    return home / 'harnesses' / 'opencode-auth.json'


def _owned(home):
    path = _receipt(home)
    if not path.exists():
        return []
    ids = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(ids, list) or not all(isinstance(i, str) and re.fullmatch(r'axurion-[0-9a-f]{32}', i) for i in ids):
        raise ValueError('Registro de autenticação do OpenCode inválido.')
    return ids


def remove(home, exe):
    ids = _owned(home)
    if not ids:
        return
    if not exe:
        raise ValueError('OpenCode ausente. Não foi possível remover a credencial nativa.')
    entries = _credentials(home, exe)
    for ident in ids:
        if entries.get(ident) == LABEL:
            _auth(home, exe, 'logout', 'axurion', ident)
    _receipt(home).unlink(missing_ok=True)


def sync(home, exe, version, key, atomic):
    if not exe or not version or version < MIN_VERSION:
        return
    ids = _owned(home)
    entries = _credentials(home, exe)
    if any(i not in ids or label != LABEL for i, label in entries.items()):
        raise ValueError('Já existe uma conta Axurion independente no OpenCode. Confira opencode auth list.')

    # Import skips existing IDs. Stage a fresh ID before removing the old one.
    # Persist both IDs first so logout can also recover an interrupted rotation.
    ident = 'axurion-' + uuid.uuid4().hex
    atomic(_receipt(home), json.dumps([*entries, ident]))
    _auth(home, exe, 'import', payload=[{
        'id': ident, 'integrationID': 'axurion', 'label': LABEL, 'active': True,
        'value': {'type': 'key', 'key': key},
    }])
    if _credentials(home, exe).get(ident) != LABEL:
        raise ValueError('O OpenCode não confirmou a credencial da Axurion.')
    for previous in entries:
        _auth(home, exe, 'logout', 'axurion', previous)
    atomic(_receipt(home), json.dumps([ident]))
    print('Credencial Axurion salva também no OpenCode para uso por outros aplicativos.')
