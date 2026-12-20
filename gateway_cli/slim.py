"""Opt-in Slim integration for the official OpenCode CLI."""
import os
import subprocess
import sys
import time
from pathlib import Path

from .harnesses import jsonc
from .harnesses.managed import read_json

PLUGIN = 'oh-my-opencode-slim'
PACKAGE = PLUGIN + '@3.0.9'
MIN_VERSION = (2, 4, 3)
DEFAULT_MODELS = {
    'orchestrator': 'astra-coding',
    'fixer': 'axurion-coding',
    'oracle': 'astra-coding',
    'explorer': 'astra-flash',
    'designer': 'astra-coding',
}
ROLES = tuple(DEFAULT_MODELS)


def installed(folder):
    for name in ('opencode.json', 'opencode.jsonc'):
        entries = read_json(folder / name).get('plugins', [])
        if not isinstance(entries, list):
            raise ValueError('Lista de plugins do OpenCode inválida.')
        for entry in entries:
            if isinstance(entry, list) and entry:
                entry = entry[0]
            if isinstance(entry, str) and entry.split('@', 1)[0] == PLUGIN:
                return True
    return False


def settings_path(folder):
    path = folder / (PLUGIN + '.jsonc')
    return path if path.exists() else path.with_suffix('.json')


def prepare(source, available, default, choices):
    doc = jsonc.loads(source)
    presets = doc.get('presets', {})
    if not isinstance(presets, dict) or not isinstance(presets.get('axurion', {}), dict):
        raise ValueError('Formato de presets do Slim inválido.')
    current = presets.get('axurion', {})
    output = source
    for role in ROLES:
        previous = current.get(role, {})
        if not isinstance(previous, dict):
            raise ValueError(f'Configuração inválida para {role}.')
        if role not in choices and 'model' in previous:
            continue
        preferred = DEFAULT_MODELS[role]
        model = choices.get(role, preferred if preferred in available else default)
        if model not in available:
            model = model.removeprefix('axurion/')
        if model not in available:
            raise ValueError(f'Modelo indisponível para {role}: {model}. Consulte axurion models e axurion sync opencode.')
        output = jsonc.set_value(output, ('presets', 'axurion', role, 'model'), 'axurion/' + model)
    return jsonc.set_value(output, ('preset',), 'axurion')


def enable_helium(source, bridge):
    doc = jsonc.loads(source)
    if 'acp_run' in doc.get('disabled_tools', []) or 'helium' in doc.get('disabled_agents', []):
        raise ValueError('O Slim está com acp_run ou helium desativado.')
    if not isinstance(doc.get('acpAgents', {}), dict):
        raise ValueError('Seção acpAgents inválida.')
    agent = {
        'command': bridge[0],
        'args': bridge[1:],
        'description': 'Executor principal de implementação no Antigravity com Gemini Helium High.',
        'wrapperModel': doc['presets']['axurion']['orchestrator']['model'],
        'permissionMode': 'ask',
        'timeoutMs': 600000,
        'orchestratorPrompt': (
            'Delegate implementation and code edits to @helium first. Give it the objective, '
            'allowed files, constraints and acceptance criteria. Keep planning and review here. '
            'Use @fixer as the backup executor only if Helium is unavailable, out of quota or '
            'has failed. Never run both on the same files concurrently. Before handing off, '
            'confirm Helium has stopped and review its diff. Delegate only remaining work. '
            'On permission denial, cancellation or uncertain execution state, stop and ask the user. '
            'Respect explicit user routing. Verify results with tests.'
        ),
        'prompt': (
            'Call acp_run once with agent="helium", model="gemini-helium" and the full delegated '
            'task including scope and constraints. The bridge verifies high effort. Report the '
            'result, changes and tests, or the exact failure and any partial work. Never retry '
            'with another model or bypass permission decisions.'
        ),
    }
    existing = doc.get('acpAgents', {}).get('helium')
    if existing is not None and existing != agent:
        raise ValueError('Já existe um agente helium diferente. Revise acpAgents.helium no Slim.')
    return jsonc.set_value(source, ('acpAgents', 'helium'), agent)


def configure(exe, adapter, config, atomic, choices, *, offer=False, bridge=None):
    folder = adapter.path().parent
    custom = os.environ.get('OPENCODE_CONFIG_DIR')
    if custom:
        folder = Path(custom).expanduser().resolve()
    present = installed(folder)
    if offer:
        action = 'Ativar' if present else 'Instalar oh-my-opencode-slim e ativar'
        answer = input(f'{action} o preset global Axurion do Slim para coordenar e delegar tarefas? [s/N] ')
        if answer.strip().lower() not in ('s', 'sim', 'y', 'yes'):
            return
    path = settings_path(folder)
    source = path.read_text(encoding='utf-8') if path.exists() else '{}\n'
    provider = read_json(adapter.path()).get('providers', {}).get('axurion', {})
    available = provider.get('models')
    if not isinstance(available, dict) or not available:
        raise ValueError('Catálogo Axurion ausente. Execute axurion sync opencode.')
    output = prepare(source, available, config['model'], choices)
    if bridge:
        output = enable_helium(output, bridge)
    if not present:
        env = os.environ.copy()
        env.pop('AXURION_API_KEY', None)
        for name in ('opencode.json', 'opencode.jsonc'):
            host = folder / name
            if host.is_file():
                atomic(host.with_name(f'{name}.axurion.{time.time_ns()}.bak'), host.read_bytes())
        print('Instalando ' + PACKAGE + ' pelo OpenCode…', flush=True)
        result = subprocess.run([exe, 'plugin', 'add', PACKAGE], env=env, timeout=180)
        if result.returncode or not installed(folder):
            raise ValueError('O OpenCode não confirmou a instalação do Slim.')
    if source != output:
        if path.exists():
            if path.read_text(encoding='utf-8') != source:
                raise ValueError('A configuração do Slim mudou durante a instalação. Tente novamente.')
            atomic(path.with_name(f'{path.name}.axurion.{time.time_ns()}.bak'), path.read_bytes())
        atomic(path, output)
    doc = jsonc.loads(output)
    agents = doc['presets']['axurion']
    print('Slim · preset axurion · ' + ' | '.join(f'{r}: {agents[r]["model"]}' for r in ROLES))
    if bridge:
        print('Executor principal: Gemini Helium High via Antigravity. Alternativa: @fixer.')
    if doc.get('agents') or os.environ.get('OH_MY_OPENCODE_SLIM_PRESET'):
        print('Confira as substituições em agents e OH_MY_OPENCODE_SLIM_PRESET.', file=sys.stderr)
    if offer:
        print('Para escolher modelos diferentes por agente, consulte axurion slim --help.')
    print('Abra uma nova sessão do OpenCode. Se já estiver aberto, use /reload.')


def offer_after_setup(exe, version, adapter, config, atomic):
    if not version or version < MIN_VERSION or not sys.stdin.isatty():
        return
    try:
        configure(exe, adapter, config, atomic, {}, offer=True)
    except (OSError, ValueError, EOFError, subprocess.TimeoutExpired) as exc:
        print(f'Slim opcional não configurado: {exc}. Tente axurion slim mais tarde.', file=sys.stderr)
