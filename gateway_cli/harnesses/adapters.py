"""Harness integration using native configuration, without persisted secrets."""
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .base import Harness
from .managed import digest, read_json, update_provider

EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')

OPENCODE_VALUES = {'--server', '--prompt', '--log-level', '--agent', '--session', '-s',
                   '--port', '--hostname', '--title', '--model', '-m', '--effort'}
OPENCODE_SWITCHES = {'--standalone', '--auto', '--print-logs', '--continue', '-c', '--yolo',
                     '--dangerously-skip-permissions', '--fork', '--no-orchestrator', '--no-plugins'}
OPENCODE_COMMANDS = {'run', 'mini', 'serve', 'models', 'stats', 'web', 'attach', 'agent', 'session',
                     'upgrade', 'update', 'uninstall', 'acp', 'api', 'debug', 'auth', 'login', 'mcp',
                     'plugin', 'service', 'reload', 'machine', 'pair'}
OPENCODE_BOOLEANS = {'true', 'false', 'yes', 'no', 'on', 'off', '1', '0', 'y', 'n'}
OPENCODE_FALSE = {'false', 'no', 'off', '0', 'n'}
OPENCODE_RUN_VALUES = {'--format', '--file', '-f'}
OPENCODE_RUN_SWITCHES = {'--worktree', '-w', '--archived', '--thinking'}
OPENCODE_MINI_VALUES = {'--replay-limit'}
OPENCODE_MINI_SWITCHES = {'--replay', '--no-replay', '--demo'}

def opencode_tokens(arguments):
    """Yield identifiable option and subcommand indices; stop at ambiguous arity."""
    i = 0
    command = None
    while i < len(arguments):
        arg = arguments[i]
        if arg == '--':
            yield i, '--'
            break
        option = arg.split('=', 1)[0]
        values = OPENCODE_VALUES | (OPENCODE_RUN_VALUES if command == 'run' else OPENCODE_MINI_VALUES if command == 'mini' else {'--max-count', '-n', '--format', '--directory'} if command == 'session' else set())
        switches = OPENCODE_SWITCHES | (OPENCODE_RUN_SWITCHES if command == 'run' else OPENCODE_MINI_SWITCHES if command == 'mini' else {'--sanitize'} if command == 'session' else set())
        negative = option.startswith('--no-') and '--' + option[5:] in switches
        if command == 'run' and arg == '-cf':
            yield i, '-c'
            yield i, '-f'
            if i + 1 < len(arguments) and not arguments[i + 1].startswith('-'): i += 1
        elif option in values:
            yield i, option
            if '=' not in arg and i + 1 < len(arguments) and not arguments[i + 1].startswith('-'): i += 1
        elif option in switches or negative:
            yield i, option
            if option not in ('--worktree', '-w') and '=' not in arg and i + 1 < len(arguments) and arguments[i + 1] in OPENCODE_BOOLEANS: i += 1
        elif arg.startswith('-'):
            yield i, None
            break
        elif command is None and arg in OPENCODE_COMMANDS:
            command = arg
            yield i, command
            if command not in ('run', 'mini'): break
        i += 1

def opencode_options(arguments):
    return (option for _, option in opencode_tokens(arguments))


def opencode_boolean(arguments, index):
    arg = arguments[index]
    if arg.startswith('--no-'): return False
    if '=' in arg: value = arg.split('=', 1)[1]
    elif index + 1 < len(arguments) and arguments[index + 1] in OPENCODE_BOOLEANS: value = arguments[index + 1]
    else: return True
    if value in OPENCODE_FALSE: return False
    if value in OPENCODE_BOOLEANS: return True
    return None

class Adapter(Harness):
    def state(self, home): return home / 'harnesses' / (self.name + '.json')
    def configured(self, home):
        try:
            state = read_json(self.state(home))
            if not hasattr(self, 'path'): return state.get('isolated') is True
            provider = read_json(self.path()).get('providers', {}).get('axurion')
            return provider is not None and digest(provider) in (state.get('digest'), state.get('previous_digest'))
        except (OSError, ValueError, TypeError, AttributeError):
            return False
    def sync(self, home, config, models, atomic): raise NotImplementedError
    def uninstall(self, home, atomic): raise NotImplementedError

class OpenCode(Adapter):
    def detect(self): return shutil.which("axurion-opencode")
    def path(self):
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'opencode'
        json_path, jsonc_path = base/'opencode.json', base/'opencode.jsonc'
        if json_path.exists() and jsonc_path.exists():
            # OpenCode merges JSON first and JSONC second. Do not shadow an
            # existing provider in the lower-precedence file.
            providers = read_json(json_path).get('providers', {})
            if not isinstance(providers, dict) or 'axurion' in providers:
                raise ValueError('Provider axurion em opencode.json conflita com opencode.jsonc; nenhuma alteração aplicada.')
        return jsonc_path if jsonc_path.exists() else json_path
    def sync(self, home, config, models, atomic):
        # OpenCode v2 custom-provider schema. The raw request body carries
        # reasoning_effort; gateway routing still requires end-to-end validation.
        if not models: raise ValueError('Catálogo vazio; configuração não alterada.')
        variants = [{'id': e, 'body': {'reasoning_effort': e}} for e in EFFORTS]
        provider = {'package': '@opencode/ai/providers/openai-compatible', 'name': 'Axurion AI Gateway',
                    'settings': {'baseURL': config['base_url'], 'apiKey': '{env:AXURION_API_KEY}'},
                    'models': {m.id: {'name': m.id, 'variants': variants} for m in models}}
        update_provider(self.path(), self.state(home), 'providers', provider, atomic)
    def uninstall(self, home, atomic): update_provider(self.path(), self.state(home), 'providers', None, atomic, True)
    def command(self, exe, model, effort, extra):
        return [exe, *extra]

class Codex(Adapter):
    pass

class Pi(Adapter):
    def path(self): return Path(os.environ.get('PI_CODING_AGENT_DIR') or Path.home()/'.pi'/'agent')/'models.json'
    def sync(self, home, config, models, atomic):
        if not models: raise ValueError('Catálogo vazio; configuração não alterada.')
        eligible = []
        missing_limits = False
        for model in models:
            entry = {'id': model.id, 'name': model.id}
            for source, target in (('context_window', 'contextWindow'), ('max_output_tokens', 'maxTokens')):
                value = model.metadata.get(source)
                if type(value) is int and value > 0: entry[target] = value
                else: missing_limits = True
            eligible.append(entry)
        if missing_limits:
            import warnings
            warnings.warn('Pi usará seus limites padrão para modelos sem metadados; confirme-os no gateway antes de usar.', UserWarning)
        provider = {'baseUrl': config['base_url'], 'api': 'openai-responses', 'apiKey': '$AXURION_API_KEY', 'models': eligible}
        update_provider(self.path(), self.state(home), 'providers', provider, atomic)
    def uninstall(self, home, atomic): update_provider(self.path(), self.state(home), 'providers', None, atomic, True)

class Claude(Adapter):
    # Claude is isolated via process environment rather than modifying settings.
    def sync(self, home, config, models, atomic):
        atomic(self.state(home), '{"isolated": true}\n')
    def uninstall(self, home, atomic): self.state(home).unlink(missing_ok=True)
    def command(self, exe, model, effort, extra): return [exe, '--model', model, '--effort', effort, *extra]
    @staticmethod
    def base_url(url):
        parts = urlsplit(url); path = parts.path.rstrip('/')
        if path.endswith('/v1'): path = path[:-3]
        return urlunsplit((parts.scheme, parts.netloc, path, '', ''))
