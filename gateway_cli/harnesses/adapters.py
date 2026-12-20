"""Harness integration using native configuration, without persisted secrets."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .base import Harness
from .managed import digest, read_json, update_provider

EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')

class Adapter(Harness):
    def state(self, home): return home / 'harnesses' / (self.name + '.json')
    def configured(self, home):
        try:
            state = read_json(self.state(home))
            if not hasattr(self, 'path'): return state.get('isolated') is True
            provider = read_json(self.path()).get(state.get('section', 'providers'), {}).get('axurion')
            return provider is not None and digest(provider) in (state.get('digest'), state.get('previous_digest'))
        except (OSError, ValueError, TypeError, AttributeError):
            return False
    def sync(self, home, config, models, atomic): raise NotImplementedError
    def uninstall(self, home, atomic): raise NotImplementedError

class OpenCode(Adapter):
    def detect(self):
        return shutil.which('opencode')

    @staticmethod
    def version(exe):
        if not exe: return None
        proc = subprocess.run([exe, '--version'], capture_output=True, text=True, timeout=10)
        if proc.returncode:
            raise ValueError('Falha ao consultar a versão do OpenCode.')
        match = re.match(r'(?:opencode )?v?(\d+)\.(\d+)\.(\d+)', proc.stdout.strip())
        return tuple(map(int, match.groups())) if match else None

    def section(self, home):
        return read_json(self.state(home)).get('section', 'providers')

    def matches_endpoint(self, home, url):
        state = read_json(self.state(home))
        if not state: return True  # No stored endpoint for legacy overrides.
        section = self.section(home)
        provider = read_json(self.path()).get(section, {}).get('axurion', {})
        return provider.get('options' if section == 'provider' else 'settings', {}).get('baseURL') == url

    def path(self):
        base = Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config'))/'opencode'
        json_path, jsonc_path = base/'opencode.json', base/'opencode.jsonc'
        if json_path.exists() and jsonc_path.exists():
            # OpenCode merges JSON first and JSONC second. Do not shadow an
            # existing provider in the lower-precedence file.
            doc = read_json(json_path)
            if any(not isinstance(doc.get(k, {}), dict) or 'axurion' in doc[k] for k in ('provider','providers') if k in doc):
                raise ValueError('Provider axurion em opencode.json conflita com opencode.jsonc; nenhuma alteração aplicada.')
        return jsonc_path if jsonc_path.exists() else json_path
    def sync(self, home, config, models, atomic, *, exe=None):
        if not models: raise ValueError('Catálogo vazio; configuração não alterada.')
        variants = [{'id': e, 'body': {'reasoning_effort': e}} for e in EFFORTS]
        provider = {'package': '@opencode/ai/providers/openai-compatible', 'name': 'Axurion AI Gateway',
                    'settings': {'baseURL': config['base_url'], 'apiKey': '{env:AXURION_API_KEY}'},
                    'models': {m.id: {'name': m.id, 'variants': variants} for m in models}}
        section = 'providers'
        version = self.version(exe)
        if version and version[0] == 1:
            section = 'provider'
            provider = {'npm': '@ai-sdk/openai-compatible', 'name': provider['name'],
                        'options': provider['settings'], 'models': {m.id: {'name': m.id} for m in models}}
        update_provider(self.path(), self.state(home), section, provider, atomic)
        return version
    def uninstall(self, home, atomic):
        update_provider(self.path(), self.state(home), self.section(home), None, atomic, True)
    def command(self, exe, model, effort, extra):
        return [exe, *extra]

class Codex(Adapter):
    pass

class Pi(Adapter):
    def path(self): return Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home()/'.pi'/'agent'))/'models.json'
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
