"""Axurion Gateway CLI. Standard-library core, optional system keyring."""
import argparse
import getpass
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
import uuid
import warnings
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import __version__, updater, opencode_install, orchestrator_kit
from .harnesses import jsonc
from .core.model_registry import parse_catalogue
from .harnesses import HARNESSES
from .harnesses.adapters import (OPENCODE_VALUES, OPENCODE_SWITCHES, OPENCODE_COMMANDS, opencode_options, opencode_tokens,
                                OPENCODE_RUN_VALUES, OPENCODE_RUN_SWITCHES, OPENCODE_MINI_VALUES, OPENCODE_MINI_SWITCHES,
                                opencode_boolean)

MARK = '# Managed by Axurion Gateway CLI'
OLD_MARK = '# Managed by Axurion Gateway Setup'
SERVICE = 'Axurion Gateway CLI'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
DEFAULT_URL = 'https://ai.axurion.com.br/v1'
DEFAULT_MODEL = 'astra-coding'
PROFILE = 'axurion'
PROVIDER = 'axurion_gateway'

class CLIError(Exception):
    pass

class HTTPError(CLIError):
    def __init__(self, status):
        self.status = status
        super().__init__(f'HTTP {status}: ' + {401:'chave ausente ou inválida',403:'acesso negado',404:'endpoint ou modelo não encontrado',409:'conflito de estado/sessão',429:'limite de utilização',500:'erro no servidor',502:'gateway indisponível',503:'serviço indisponível'}.get(status,'requisição recusada'))

def app_home():
    return Path(os.environ.get('AXURION_HOME') or (Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Axurion' if os.name == 'nt' else Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config') / 'axurion')).expanduser().resolve()

def codex_home():
    return Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').expanduser().resolve()

def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != 'nt':
        path.chmod(0o700)

def atomic(path, content, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.axurion-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content if isinstance(content, bytes) else content.encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        if os.name != 'nt': os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def normalize_url(raw):
    try:
        p = urlsplit(raw.strip()); _ = p.port
    except ValueError as e:
        raise CLIError('URL inválida.') from e
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.query or p.fragment or any(c.isspace() or ord(c)<32 for c in raw.strip()):
        raise CLIError('Informe URL HTTP(S), sem usuário, senha, query ou fragmento.')
    if p.scheme == 'http':
        try: local = ipaddress.ip_address(p.hostname).is_loopback
        except ValueError: local = p.hostname.lower() == 'localhost'
        if not local: raise CLIError('HTTP é permitido somente em loopback. Use HTTPS para acesso remoto autorizado.')
    return urlunsplit((p.scheme,p.netloc,p.path.rstrip('/') or '/v1','',''))

def valid_key(key):
    if not key or any(ord(c)<33 or ord(c)>126 for c in key):
        raise CLIError('API Key inválida: informe um token ASCII sem espaços.')
    return key

def valid_model(model):
    if not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,200}', model): raise CLIError('ID de modelo inválido.')
    return model

def config(home):
    try: c = json.loads((home/'config.json').read_text(encoding='utf-8'))
    except FileNotFoundError: raise CLIError('Gateway não configurado. Execute axurion setup.') from None
    except (ValueError, OSError): raise CLIError('Configuração local inválida.') from None
    if not isinstance(c,dict) or c.get('storage') not in ('keyring','file','env') or not isinstance(c.get('base_url'),str) or not isinstance(c.get('model'),str) or c.get('effort') not in EFFORTS: raise CLIError('Configuração local inválida.')
    if c.get('default_harness', 'opencode') not in HARNESSES: raise CLIError('Harness padrão inválido.')
    c['base_url']=normalize_url(c['base_url']); valid_model(c['model'])
    return c

def save_config(home,c):
    private_dir(home); atomic(home/'config.json',json.dumps(c,indent=2,ensure_ascii=False)+'\n')

def keyring_backend():
    try:
        import keyring
        b=keyring.get_keyring()
        # Only known OS-backed implementations, not plaintext/third-party backends.
        if type(b).__module__ not in ('keyring.backends.macOS','keyring.backends.Windows','keyring.backends.SecretService','keyring.backends.kwallet','keyring.backends.libsecret'):
            return None
        if b.priority <= 0: return None
        return keyring
    except Exception: return None

def account(home): return str(home.resolve())

def store_key(home, storage, key):
    valid_key(key); private_dir(home)
    if storage=='file': atomic(home/'gateway.key',key)
    elif storage=='keyring':
        k=keyring_backend()
        if not k: raise CLIError('Cofre do sistema indisponível. Instale keyring ou selecione armazenamento explicitamente.')
        try: k.set_password(SERVICE,account(home),key)
        except Exception: raise CLIError('Não foi possível gravar no cofre do sistema.') from None
    elif storage=='env': raise CLIError('Modo env: forneça AXURION_API_KEY no ambiente; não gravamos a chave.')

def get_key(home,c):
    env=os.environ.get('AXURION_API_KEY')
    if env: return valid_key(env)
    if c['storage']=='env': raise CLIError('AXURION_API_KEY não está no ambiente.')
    if c['storage']=='file':
        try: return valid_key((home/'gateway.key').read_text(encoding='utf-8').strip())
        except FileNotFoundError: raise CLIError('Chave ausente. Execute axurion login.') from None
    k=keyring_backend()
    if not k: raise CLIError('Cofre do sistema indisponível neste ambiente Python.')
    try: key=k.get_password(SERVICE,account(home))
    except Exception: raise CLIError('Não foi possível ler o cofre do sistema.') from None
    if not key: raise CLIError('Chave ausente. Execute axurion login.')
    return valid_key(key)

def remove_key(home,storage):
    if storage=='file': (home/'gateway.key').unlink(missing_ok=True)
    elif storage=='keyring':
        k=keyring_backend()
        if not k: raise CLIError('Cofre indisponível; não foi possível remover a chave.')
        try:
            if k.get_password(SERVICE,account(home)): k.delete_password(SERVICE,account(home))
        except Exception: raise CLIError('Não foi possível remover a chave do cofre.') from None

def secret_prompt(label='API Key: '):
    if not sys.stdin.isatty(): raise CLIError('Use um terminal interativo para digitar a chave, ou o modo env.')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        while True:
            try:
                value = getpass.getpass(label).strip()
                return valid_key(value)
            except getpass.GetPassWarning:
                raise CLIError('Terminal não consegue ocultar a chave.') from None
            except CLIError as e:
                print(f'{e} Tente novamente.', file=sys.stderr)

def archive_path():
    p=Path(sys.argv[0]).resolve()
    return p if p.is_file() and zipfile.is_zipfile(p) else None

def launcher_bin(home):
    return home/'bin' if os.name=='nt' else Path.home()/'.local/bin'

def detect_opencode(home):
    found = HARNESSES['opencode'].detect()
    if found: return found
    path = launcher_bin(home) / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
    return str(path) if path.is_file() else None

def choose_opencode(home):
    found = detect_opencode(home)
    if found: return found
    original = shutil.which('opencode')
    if original and sys.stdin.isatty() and input(f'Axurion OpenCode não encontrado. Usar OpenCode oficial ({original}) nesta execução? [s/N] ').strip().lower() in ('s','sim','y','yes'):
        return original
    raise CLIError('Axurion OpenCode não encontrado. Execute axurion install-opencode; nenhum OpenCode oficial foi iniciado.')

def add_to_windows_path(current, directory):
    import ntpath
    norm = lambda value: ntpath.normcase(ntpath.normpath(value.strip().strip('"')))
    if any(norm(part) == norm(directory) for part in current.split(';') if part.strip()):
        return current
    return current.rstrip(';') + (';' if current.rstrip(';') else '') + directory

def register_windows_path(directory):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try: current, kind = winreg.QueryValueEx(key, 'Path')
        except FileNotFoundError: current, kind = '', winreg.REG_EXPAND_SZ
        updated = add_to_windows_path(current, str(directory))
        if updated != current: winreg.SetValueEx(key, 'Path', 0, kind, updated)
    os.environ['PATH'] = add_to_windows_path(os.environ.get('PATH', ''), str(directory))
    try:
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xffff, 0x001a, 0, 'Environment', 2, 5000, None)
    except (AttributeError, OSError): pass

def register_posix_path(profile):
    marker = '# Axurion CLI PATH'
    line = 'export PATH="$HOME/.local/bin:$PATH"'
    text = profile.read_text(encoding='utf-8') if profile.exists() else ''
    if marker not in text:
        with profile.open('a', encoding='utf-8') as f:
            if text and not text.endswith('\n'): f.write('\n')
            f.write(f'\n{marker}\n{line}\n')

def install_archive(home, source=None, preserve_launcher=False):
    home=home.expanduser().resolve()
    src=Path(source).expanduser().resolve() if source else archive_path()
    if not src: raise CLIError('Use a distribuição gateway-cli.pyz para instalar/atualizar.')
    try:
        with zipfile.ZipFile(src) as z:
            if z.testzip() is not None or not {'__main__.py','gateway_cli/cli.py','gateway_cli/__init__.py'}.issubset(z.namelist()): raise CLIError('Pacote Axurion inválido.')
    except (OSError,zipfile.BadZipFile): raise CLIError('Pacote Axurion inválido.') from None
    private_dir(home); target=home/'gateway-cli.pyz'
    bindir=launcher_bin(home); bindir.mkdir(parents=True,exist_ok=True)
    if os.name=='nt':
        launch=bindir/'axurion.cmd'
        # Windows launcher uses absolute interpreter and archive paths.
        content=f'@echo off\r\nrem Managed by Axurion Gateway CLI\r\n"{sys.executable}" "{target}" --home "{home}" %*\r\n'
    else:
        import shlex
        launch=bindir/'axurion'
        content=f'#!/bin/sh\n{MARK}\nexec {shlex.quote(sys.executable)} {shlex.quote(str(target))} --home {shlex.quote(str(home))} "$@"\n'
    if launch.exists() and 'Managed by Axurion Gateway CLI' not in launch.read_text(encoding='utf-8',errors='replace'):
        raise CLIError(f'Comando existente não gerenciado: {launch}.')
    encoded_target = str(target) if os.name == 'nt' else shlex.quote(str(target))
    if preserve_launcher and launch.exists() and encoded_target not in launch.read_text(encoding='utf-8',errors='replace'):
        raise CLIError(f'Comando existente aponta para outra instalação: {launch}. Use o instalador para trocar a instalação ativa.')
    if src!=target: atomic(target,src.read_bytes())
    if not preserve_launcher or not launch.exists(): atomic(launch,content,0o700)
    return target,launch

def helper_args(home):
    installed=home/'gateway-cli.pyz'
    if not installed.exists() and archive_path(): install_archive(home,preserve_launcher=True)
    return ([str(installed)] if installed.exists() else ['-m','gateway_cli'])+['--home',str(home),'_token']

def check_profile(ch):
    base=ch/'config.toml'; p=ch/'axurion.config.toml'
    if base.exists():
        try: b=tomllib.loads(base.read_text(encoding='utf-8-sig'))
        except (ValueError,OSError): raise CLIError('config.toml principal inválido; não foi alterado.') from None
        if PROVIDER in b.get('model_providers',{}): raise CLIError(f'Provedor {PROVIDER} já existe no config.toml principal. Resolva o conflito manualmente.')
    if p.exists() and not p.read_text(encoding='utf-8').startswith((MARK,OLD_MARK)):
        raise CLIError('Perfil axurion existente não gerenciado. Preserve/renomeie-o antes de continuar.')
    return p

def write_profile(home,c,ch=None,python=None):
    ch=ch or codex_home(); p=check_profile(ch); ch.mkdir(parents=True,exist_ok=True)
    q=lambda v:json.dumps(str(v),ensure_ascii=False)
    args=', '.join(q(x) for x in helper_args(home))
    text=f'''{MARK}
model = {q(c['model'])}
model_provider = "{PROVIDER}"
model_reasoning_effort = {q(c['effort'])}
web_search = "disabled"

[model_providers.{PROVIDER}]
name = "Axurion AI Gateway"
base_url = {q(c['base_url'])}
wire_api = "responses"
supports_websockets = false

[model_providers.{PROVIDER}.auth]
command = {q(python or sys.executable)}
args = [{args}]
timeout_ms = 5000
refresh_interval_ms = 300000
'''
    tomllib.loads(text)
    if p.exists() and p.read_text(encoding='utf-8')!=text:
        atomic(ch/f'axurion.config.{time.time_ns()}.bak',p.read_bytes())
    atomic(p,text); return p

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None

def request(c,key,path,body=None,timeout=15,session=None):
    url=c['base_url']+path
    headers={'Authorization':'Bearer '+valid_key(key),'Accept':'application/json','User-Agent':'AxurionGatewayCLI/'+__version__}
    if session: headers['X-Axurion-Session-Id']=session
    data=None
    if body is not None:
        data=json.dumps(body).encode(); headers['Content-Type']='application/json'
    req=urllib.request.Request(url,data=data,headers=headers,method='POST' if body is not None else 'GET')
    start=time.monotonic()
    try:
        # Honor platform proxy settings, validate TLS, never forward secrets through redirects.
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as r:
            raw=r.read(8*1024*1024+1)
            if len(raw)>8*1024*1024: raise CLIError('Resposta grande demais.')
            try: result=json.loads(raw)
            except ValueError: raise CLIError('Resposta não é JSON; confirme a Base URL.') from None
    except urllib.error.HTTPError as e:
        e.close(); raise HTTPError(e.code) from None
    except (urllib.error.URLError,TimeoutError,OSError): raise CLIError('Falha de conexão/TLS ou timeout. Confira URL, rede e certificado.') from None
    return result,round((time.monotonic()-start)*1000)

def model_ids(result):
    if not isinstance(result,dict) or not isinstance(result.get('data'),list): raise CLIError('Formato inesperado do catálogo de modelos.')
    return [model.id for model in parse_catalogue(result)]

def dashboard_url(c):
    p=urlsplit(c['base_url']); base=p.path.rstrip('/')
    if base.endswith('/v1'): base=base[:-3]
    return urlunsplit((p.scheme,p.netloc,base+'/v0/resource/plugins/axurion-intelligent-router/admin','',''))

def summarize_server_usage(result):
    # API-key identifiers may contain actual provider secrets. Never print or persist them.
    if not isinstance(result,dict): raise CLIError('Formato inesperado de uso remoto.')
    rows=[]
    for provider, entries in result.items():
        if not isinstance(entries,dict): continue
        counts=[e for e in entries.values() if isinstance(e,dict) and any(type(e.get(k)) is int for k in ('success','failed'))]
        if not counts: continue
        # Only aggregate numeric counters; no provider or credential names from the response.
        rows.append({'credentials':len(counts),'success':sum(max(0,e.get('success',0)) for e in counts if type(e.get('success')) is int),'failed':sum(max(0,e.get('failed',0)) for e in counts if type(e.get('failed')) is int)})
    if result and not rows: raise CLIError('Formato de uso remoto não reconhecido. Consulte o painel.')
    return {'scope':'Contadores de API keys reportados pelo servidor; podem não incluir OAuth, tokens ou cotas.', 'provider_groups':len(rows), 'credentials':sum(r['credentials'] for r in rows), 'success':sum(r['success'] for r in rows), 'failed':sum(r['failed'] for r in rows)}

def server_usage(c, as_json=False):
    if not sys.stdin.isatty(): raise CLIError('Uso remoto exige uma chave administrativa digitada em terminal interativo.')
    key=secret_prompt('Management Key (não será armazenada): ')
    p=urlsplit(c['base_url']); root=p.path[:-3] if p.path.endswith('/v1') else p.path
    admin_c={'base_url':urlunsplit((p.scheme,p.netloc,root,'',''))}
    try: result,_=request(admin_c,key,'/v8/management/observability/usage/api-keys')
    except HTTPError as e:
        if e.status!=404: raise
        result,_=request(admin_c,key,'/v0/management/api-key-usage')
    summary=summarize_server_usage(result)
    print(json.dumps(summary,indent=2,ensure_ascii=False) if as_json else f'{summary["scope"]}\nCredenciais: {summary["credentials"]} | Sucesso: {summary["success"]} | Falhas: {summary["failed"]}')

def choose_storage(explicit,old=None):
    if explicit: return explicit
    if old: return old
    if keyring_backend(): return 'keyring'
    if not sys.stdin.isatty(): raise CLIError('Sem cofre disponível. Escolha --storage env ou --storage file explicitamente.')
    print('Cofre do sistema indisponível. A chave pode ficar no ambiente ou em arquivo local NÃO criptografado, protegido pelas permissões do usuário.')
    choice=input('Armazenamento [file/env, padrão file]: ').strip().lower() or 'file'
    if choice not in ('env','file'): raise CLIError('Escolha env ou file.')
    return choice

def offer_harness_install(adapter):
    if adapter.detect(): return True
    if adapter.name == 'opencode':
        print('Axurion OpenCode não encontrado. Execute axurion install-opencode para instalá-lo.')
        return False
    packages = {'codex': '@openai/codex',
                'pi': '@earendil-works/pi-coding-agent', 'claude': '@anthropic-ai/claude-code@latest'}
    npm = shutil.which('npm')
    print(f'{adapter.display_name} não encontrado. Instalação oficial via npm: {packages[adapter.name]}')
    if not npm or not sys.stdin.isatty():
        print('Instale-o manualmente usando a documentação oficial; nenhuma instalação foi iniciada.')
        return False
    if input('Instalar globalmente com npm? [s/N] ').strip().lower() not in ('s','sim','y','yes'): return False
    command=[npm,'install','-g']
    if adapter.name == 'pi': command.append('--ignore-scripts')
    command.append(packages[adapter.name])
    if subprocess.call(command): raise CLIError(f'Falha ao instalar {adapter.display_name}.')
    if not adapter.detect(): print('Instalação concluída; verifique se o diretório global do npm está no PATH.')
    return bool(adapter.detect())

def setup(home,args):
    old=config(home) if (home/'config.json').exists() else None
    raw=args.url or (input(f'Base URL [{old["base_url"] if old else DEFAULT_URL}]: ').strip() or (old['base_url'] if old else DEFAULT_URL))
    c={'base_url':normalize_url(raw),'model':valid_model(args.model or (old['model'] if old else DEFAULT_MODEL)), 'effort':args.effort or (old['effort'] if old else 'medium'), 'storage':choose_storage(args.storage,old['storage'] if old else None)}
    if old and 'default_harness' in old: c['default_harness']=old['default_harness']
    if c['storage']=='env':
        print('Modo env: defina AXURION_API_KEY no ambiente antes de usar o gateway.')
    else:
        if c['storage']=='file': print('Aviso: chave local NÃO criptografada; protegida pelas permissões do usuário.')
        store_key(home,c['storage'],secret_prompt())
    save_config(home,c)
    try: p=write_profile(home,c)
    except (CLIError, OSError) as e:
        p='não configurado'
        print(f'Codex não configurado: {e}. As demais integrações continuam disponíveis.',file=sys.stderr)
    if old and old['storage']!=c['storage']:
        try: remove_key(home,old['storage'])
        except CLIError as e: print('Aviso: remova a credencial antiga manualmente: '+str(e),file=sys.stderr)
    print(f'Perfil: {p}\nModelo: {c["model"]} ({c["effort"]})\nNenhuma inferência realizada.')
    if getattr(args, 'offline', False):
        print('Modo offline: execute axurion sync opencode quando estiver online para configurar a integração.')
        return
    if sys.stdin.isatty():
        print('Harnesses disponíveis:')
        for adapter in HARNESSES.values():
            exe = detect_opencode(home) if adapter.name == 'opencode' else adapter.detect()
            print(f'  {adapter.display_name}: {"instalado" if exe else "não instalado"}')
        if not detect_opencode(home): print('Axurion OpenCode não encontrado. Execute axurion install-opencode para instalá-lo.')
        print(f'Harness padrão: {c.get("default_harness", "opencode")} | Modelo: {c["model"]} | Reasoning: {c["effort"]}')
        if input('Configurar OpenCode e os demais harnesses instalados? [S/n] ').strip().lower() in ('', 's', 'sim', 'y', 'yes'):
            models = None
            for name, adapter in HARNESSES.items():
                if name == 'codex' or (name != 'opencode' and not adapter.detect()): continue
                try:
                    if name in ('opencode', 'pi') and models is None:
                        models=parse_catalogue(request(c,get_key(home,c),'/models')[0])
                    adapter.sync(home,c,models or [],atomic)
                    print(f'{adapter.display_name}: integração configurada.')
                except (CLIError, ValueError, OSError) as e:
                    print(f'{adapter.display_name} não configurado: {e}. Execute axurion sync {name} mais tarde.',file=sys.stderr)
    else: print('Execute axurion sync opencode para configurar o harness padrão.')

def append_usage(home,c,result,ms,model,effort):
    u=result.get('usage') or {}; row={'time':int(time.time()),'gateway':c['base_url'],'model':model,'effort':effort,'latency_ms':ms}
    for k in ('prompt_tokens','completion_tokens','total_tokens','input_tokens','output_tokens'):
        if isinstance(u.get(k),int) and u[k]>=0: row[k]=u[k]
    private_dir(home)
    p=home/'probe-usage.jsonl'; fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
    with os.fdopen(fd,'a',encoding='utf-8') as f: f.write(json.dumps(row)+'\n')

def show_usage(home,c,as_json=False):
    p=home/'probe-usage.jsonl'; rows=[]
    if p.exists():
        for line in p.read_text(encoding='utf-8').splitlines():
            try:
                r=json.loads(line)
                if r.get('gateway')==c['base_url']: rows.append(r)
            except (ValueError,AttributeError): pass
    summary={'scope':'Somente testes de inferência feitos por esta CLI; não inclui Codex/Orca ou cotas remotas.', 'requests':len(rows),'total_tokens_reported':sum(r.get('total_tokens',0) for r in rows),'dashboard':dashboard_url(c)}
    print(json.dumps(summary,ensure_ascii=False,indent=2) if as_json else f'{summary["scope"]}\nTestes: {summary["requests"]}\nTokens reportados: {summary["total_tokens_reported"]}\nUso global: {summary["dashboard"]}')

def build_parser():
    p=argparse.ArgumentParser(prog='axurion',description='Axurion Gateway CLI — um perfil, vários modelos.')
    p.add_argument('--version',action='version',version=__version__); p.add_argument('--home',type=Path,help=argparse.SUPPRESS)
    p.add_argument('--model'); p.add_argument('--effort',choices=EFFORTS)
    p.add_argument('--yolo',action='store_true',help='Ativar aprovações automáticas nativas somente nesta sessão (reduz proteções); OpenCode rejeita conflito com --auto falso.')
    p.add_argument('--no-orchestrator',action='store_true',help='Desativar integração automática do Orchestrator nesta execução.')
    sp=p.add_subparsers(dest='cmd')
    s=sp.add_parser('setup',help='Configurar URL, chave e perfil Codex'); s.add_argument('--url'); s.add_argument('--model'); s.add_argument('--effort',choices=EFFORTS); s.add_argument('--storage',choices=('keyring','file','env'))
    s=sp.add_parser('install',help='Instalar launcher ou integrar harness'); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES)); s.add_argument('--all',action='store_true'); s.add_argument('--setup',action='store_true'); s.add_argument('--offline',action='store_true'); s.add_argument('--storage',choices=('keyring','file','env')); s.add_argument('--refresh-launcher',action='store_true',help=argparse.SUPPRESS)
    s=sp.add_parser('default',help='Mostrar ou alterar harness padrão'); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES))
    sp.add_parser('harnesses',help='Detectar harnesses no PATH')
    s=sp.add_parser('model',help='Mostrar ou alterar modelo padrão'); s.add_argument('value',nargs='?')
    s=sp.add_parser('effort',help='Mostrar ou alterar reasoning padrão'); s.add_argument('value',nargs='?',choices=EFFORTS)
    sp.add_parser('install-opencode',help='Instalar ou atualizar Axurion OpenCode a partir das releases do fork')
    for name in ('plugin', 'mcp'):
        s=sp.add_parser(name,help=f'Repassar comandos {name} ao OpenCode'); s.add_argument('args',nargs=argparse.REMAINDER)
    s=sp.add_parser('continue',help='Retomar a última sessão do harness padrão'); s.add_argument('--no-orchestrator',action='store_true',default=argparse.SUPPRESS); s.add_argument('--yolo',action='store_true',default=argparse.SUPPRESS)
    s=sp.add_parser('resume',help='Selecionar ou retomar sessão do harness padrão'); s.add_argument('session_id',nargs='?'); s.add_argument('--no-orchestrator',action='store_true',default=argparse.SUPPRESS); s.add_argument('--yolo',action='store_true',default=argparse.SUPPRESS)
    for command in ('sync', 'uninstall'):
        s=sp.add_parser(command); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES))
    for name in ('opencode', 'pi', 'claude'):
        s=sp.add_parser(name,description=('Iniciar OpenCode; valores iniciados por - exigem --opção=valor. --server e --no-standalone usam configuração do servidor. Opções ambíguas que ocultem --server são rejeitadas.' if name == 'opencode' else 'Iniciar harness; use continue ou resume [ID] para retomada nativa.')); s.add_argument('--model',default=argparse.SUPPRESS); s.add_argument('--effort',choices=EFFORTS,default=argparse.SUPPRESS); s.add_argument('--yolo',action='store_true',default=argparse.SUPPRESS,help='Ativar aprovações automáticas nativas nesta sessão.'); s.add_argument('args',nargs=argparse.REMAINDER)
    s=sp.choices['opencode']; s.add_argument('--no-orchestrator',action='store_true',default=argparse.SUPPRESS); s.add_argument('--agent',default=argparse.SUPPRESS)
    sp.add_parser('login',help='Cadastrar ou trocar chave local'); sp.add_parser('logout',help='Remover chave armazenada'); sp.add_parser('config',help='Mostrar configuração sem segredos'); sp.add_parser('doctor',help='Diagnóstico local sem rede').add_argument('harness',nargs='?',choices=tuple(HARNESSES)); sp.add_parser('dashboard',help='Abrir painel do gateway'); sp.add_parser('profile',help='Recriar perfil Codex gerenciado'); sp.add_parser('_token',help=argparse.SUPPRESS)
    for name in ('models','status','usage'):
        s=sp.add_parser(name,help={'models':'Listar modelos sem inferência','status':'Testar autenticação/conectividade sem inferência','usage':'Mostrar consumo local e link do painel'}[name]); s.add_argument('--json',action='store_true')
        if name=='usage': s.add_argument('--server',action='store_true',help='Consultar contadores remotos com management key (opcional)')
    s=sp.add_parser('test',help='Teste de inferência explícito (consome cota)'); s.add_argument('--model'); s.add_argument('--effort',choices=EFFORTS); s.add_argument('--yes',action='store_true'); s.add_argument('--protocol',choices=('chat','responses'),default='responses')
    s=sp.add_parser('codex',help='Abrir Codex com perfil Axurion',description='Iniciar Codex; use continue ou resume [ID] para retomada nativa.'); s.add_argument('--effort',choices=EFFORTS,default=argparse.SUPPRESS); s.add_argument('--model',default=argparse.SUPPRESS); s.add_argument('--yolo',action='store_true',default=argparse.SUPPRESS,help='Ativar aprovações automáticas nativas nesta sessão.'); s.add_argument('args',nargs=argparse.REMAINDER)
    s=sp.add_parser('update',help='Atualizar a CLI'); s.add_argument('package',type=Path,nargs='?')
    g=s.add_mutually_exclusive_group(); g.add_argument('--check',action='store_true'); g.add_argument('--beta',action='store_true'); g.add_argument('--version',dest='tag'); g.add_argument('--rollback',action='store_true')
    sp.add_parser('_update_check',help=argparse.SUPPRESS)
    return p

def native_resume(harness, arguments):
    if harness == 'opencode':
        for index, option in opencode_tokens(arguments):
            if option in ('--continue', '-c') and (arguments[index] == '-cf' or opencode_boolean(arguments, index) is True):
                return True
            if option in ('--session', '-s'):
                arg = arguments[index]
                return '=' in arg and bool(arg.split('=', 1)[1]) or index + 1 < len(arguments) and not arguments[index + 1].startswith('-')
            if option in (None, '--'): break
        return False
    # Recognize only options whose arity is known; an unknown option may consume
    # the next token, so guessing past it could mistake a value for a flag.
    values = {
        'codex': {'-c', '--config', '-m', '--model', '-p', '--profile', '-C', '--cd', '-s', '--sandbox', '-a', '--ask-for-approval', '--enable', '--disable', '--remote', '--remote-auth-token-env', '--local-provider', '--add-dir'},
        'opencode': OPENCODE_VALUES - {'--session', '-s'},
        'pi': {'--provider', '--model', '--thinking', '--mode', '--session-dir', '--agent-dir', '--system-prompt', '--append-system-prompt', '-e', '--extension'},
        'claude': {'--model', '--effort', '--system-prompt', '--append-system-prompt', '--settings', '--permission-mode', '--session-id', '--agent', '-n', '--name'},
    }
    switches = {
        'codex': {'--search', '--oss', '--no-alt-screen', '--no-daemon', '--strict-config', '--worktree', '--dangerously-bypass-approvals-and-sandbox'},
        'opencode': OPENCODE_SWITCHES - {'--continue', '-c'},
        'pi': {'--print', '-p', '--offline', '--no-extensions', '-ne'},
        'claude': {'--print', '-p', '--verbose', '--bare', '--dangerously-skip-permissions', '--fork-session'},
    }
    flags = {'opencode': {'--continue', '-c', '--session', '-s'},
             'pi': {'--continue', '-c', '--resume', '-r', '--session'},
             'claude': {'--continue', '-c', '--resume', '-r'}}
    i = 0
    while i < len(arguments):
        arg = arguments[i]
        if arg == '--': break
        if harness == 'codex' and arg == 'resume': return True
        option = arg.split('=', 1)[0]
        if option in flags.get(harness, set()):
            if option in ('--session', '-s'):
                return '=' in arg and bool(arg.split('=', 1)[1]) or i + 1 < len(arguments) and not arguments[i + 1].startswith('-')
            return True
        if option in values[harness]:
            if '=' not in arg:
                if i + 1 >= len(arguments): break
                i += 1
        elif option not in switches[harness]: break
        i += 1
    return False


def passthrough_offset(raw):
    """Find a native OpenCode command after known global options."""
    i = 0
    while i < len(raw):
        arg = raw[i]
        if arg in ('plugin', 'mcp'): return i
        if arg in ('--yolo', '--no-orchestrator'):
            i += 1
        elif arg in ('--home', '--model', '--effort'):
            i += 2
        elif any(arg.startswith(option + '=') for option in ('--home', '--model', '--effort')):
            i += 1
        else:
            break
    return None


def opencode_directory(arguments):
    values = OPENCODE_VALUES
    switches = OPENCODE_SWITCHES
    directory = None
    i = 0
    positional = False
    while i < len(arguments):
        arg = arguments[i]
        if arg == '--' and not positional:
            positional = True
        elif not positional and arg.startswith('-'):
            option = arg.split('=', 1)[0]
            if option in values:
                if '=' not in arg:
                    i += 1
                    if i >= len(arguments): raise ValueError('opção sem valor; diretório não identificado')
            elif option not in switches:
                raise ValueError('opção desconhecida; diretório não identificado')
        elif directory is None:
            if not positional and arg in OPENCODE_COMMANDS:
                raise ValueError('subcomando OpenCode; integração automática não aplicada')
            directory = Path(arg).resolve()
            if not directory.is_dir():
                raise ValueError('diretório não identificado; integração automática não aplicada')
        else:
            raise ValueError('múltiplos argumentos posicionais; diretório não identificado')
        i += 1
    return directory or Path.cwd()


def orchestrator_config(home, env, overrides, resume, directory, model):
    # Inline config has highest precedence, so inspect the usual file sources
    # before choosing a default or adding a potentially duplicate plugin.
    directories = [Path('/Library/Application Support/opencode') if sys.platform == 'darwin' else Path(os.environ.get('ProgramData', 'C:/ProgramData'))/'opencode' if os.name == 'nt' else Path('/etc/opencode'),
                   Path(env.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'opencode']
    if env.get('OPENCODE_CONFIG_DIR'): directories.append(Path(env['OPENCODE_CONFIG_DIR']).expanduser())
    for parent in (directory, *directory.parents):
        directories.extend([parent, parent/'.opencode'])
    paths = [directory/name for directory in directories for name in ('opencode.json', 'opencode.jsonc')]
    # Project IDs belong to OpenCode and can depend on its database and VCS.
    # Conservatively inspect every personal overlay instead of guessing the ID.
    overlays = Path(env.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'opencode'/'project'
    if overlays.is_dir():
        paths.extend(path/name for path in overlays.iterdir() if path.is_dir() for name in ('opencode.json', 'opencode.jsonc'))
    if env.get('OPENCODE_CONFIG'): paths.append(Path(env['OPENCODE_CONFIG']).expanduser())
    configs = [overrides]
    for path in paths:
        if path.is_file():
            text = path.read_text(encoding='utf-8')
            try:
                configs.append(jsonc.loads(text))
            except ValueError:
                raise ValueError('configuração JSONC inválida') from None
    for config in configs:
        if any(re.search(r'\{(?:env|file):[^}]+\}', key) for key in config):
            raise ValueError('chave de configuração contém referência não resolvida')
        for key in ('plugin', 'plugins'):
            plugins = config.get(key, [])
            if not isinstance(plugins, list): raise ValueError('lista de plugins inválida')
            for plugin in plugins:
                if isinstance(plugin, dict) and any(re.search(r'\{(?:env|file):[^}]+\}', key) for key in plugin):
                    raise ValueError('chave de plugin contém referência não resolvida')
                package = plugin.get('package', '') if isinstance(plugin, dict) else plugin[0] if isinstance(plugin, list) and plugin else plugin
                if isinstance(package, str) and re.search(r'\{(?:env|file):[^}]+\}', package):
                    raise ValueError('identidade de plugin contém referência não resolvida')
                if isinstance(package, str) and 'orchestrator' in package.lower():
                    raise ValueError('plugin Orchestrator já configurado pelo usuário')
    installed = orchestrator_kit.install(home/'orchestrator-kit')
    overrides.setdefault('plugins', []).append({'package': str(installed/'plugin'), 'options': {'models': {
        tier: f'axurion/{model}' for tier in ('TIER_ROUTER', 'TIER_FAST', 'TIER_REASONING', 'TIER_CODE', 'TIER_REVIEW')
    }}})
    if not resume and not any('default_agent' in config for config in configs):
        overrides['default_agent'] = 'orchestrator'


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    offset = passthrough_offset(raw)
    if offset is not None:
        # Validate only CLI-owned options; remaining tokens belong upstream.
        build_parser().parse_args([*raw[:offset], raw[offset]])
        try:
            parsed = build_parser().parse_args([*raw[:offset], raw[offset]])
            home = (parsed.home or app_home()).expanduser().resolve()
            exe = choose_opencode(home)
            if 'AXURION_API_KEY' in os.environ:
                env = os.environ.copy(); env.pop('AXURION_API_KEY')
                status = subprocess.call([exe, *raw[offset:]], env=env)
            else:
                status = subprocess.call([exe, *raw[offset:]])
            return 128 - status if status < 0 else status
        except (CLIError, OSError) as e:
            print(f'Erro: {e}', file=sys.stderr); return 1
    # Only the outer prefix belongs to argparse. OpenCode owns its original
    # argument stream, including options preceding a native subcommand.
    index = 0
    while index < len(raw):
        if raw[index] == 'opencode': break
        if raw[index] in ('--home', '--model', '--effort'):
            index += 2
        elif raw[index] in ('--yolo', '--no-orchestrator') or any(raw[index].startswith(option + '=') for option in ('--home', '--model', '--effort')):
            index += 1
        else:
            break
    opencode_raw = raw[index+1:] if index < len(raw) and raw[index] == 'opencode' else None
    # argparse owns help only within the unambiguous wrapper-option prefix.
    # Stop at an option value, unknown option, separator, or native positional.
    if opencode_raw is not None:
        i = 0
        while i < len(opencode_raw):
            token = opencode_raw[i]
            option = token.split('=', 1)[0]
            if token in ('--help', '-h'):
                build_parser().parse_args([*raw[:index+1], *opencode_raw[:i+1]])
            if option in ('--model', '--effort', '--agent'):
                if '=' not in token:
                    if i + 1 >= len(opencode_raw) or opencode_raw[i+1].startswith('-'): break
                    i += 1
            elif token not in ('--yolo', '--no-orchestrator'):
                break
            i += 1
    args=build_parser().parse_args([*raw[:index+1], '--', *opencode_raw] if opencode_raw is not None else raw)
    if opencode_raw is not None: args.args = opencode_raw
    home=(args.home or app_home()).expanduser().resolve()
    try:
        if args.cmd=='_update_check':
            updater.background_worker(home,__version__,atomic); return 0
        if args.cmd not in ('update','_token','doctor') and not (args.cmd == 'install' and args.offline): updater.background(home,__version__,atomic)
        if args.cmd=='install' and not args.harness and not args.all:
            _,launch=install_archive(home,preserve_launcher=not args.refresh_launcher)
            if os.name == 'nt':
                try:
                    register_windows_path(launch.parent)
                    print(f'Comando instalado: {launch}\nPATH do usuário configurado. Abra um novo terminal para usar axurion.')
                except OSError as e:
                    print(f'Aviso: não foi possível configurar o PATH automaticamente: {e}. Adicione {launch.parent} ao PATH do usuário.', file=sys.stderr)
            else:
                shell = Path(os.environ.get('SHELL', '')).name
                profile = Path.home() / ('.zshrc' if shell == 'zsh' else '.bashrc')
                if shell in ('bash', 'zsh'):
                    try:
                        register_posix_path(profile)
                        print(f'Comando instalado: {launch}\nPATH configurado em {profile}. Abra um novo terminal para usar axurion.')
                    except (OSError, UnicodeDecodeError) as e:
                        print(f'Aviso: não foi possível configurar {profile}: {e}. Adicione {launch.parent} ao PATH.', file=sys.stderr)
                else:
                    print(f'Comando instalado: {launch}\nAdicione {launch.parent} ao PATH do seu shell.')
            if args.refresh_launcher:
                profile=codex_home()/'axurion.config.toml'
                if profile.exists():
                    text=profile.read_text(encoding='utf-8')
                    if text.startswith((MARK,OLD_MARK)):
                        try: auth=tomllib.loads(text)['model_providers'][PROVIDER]['auth']
                        except (ValueError,KeyError,TypeError): auth={}
                        if any(Path(value).resolve()==home for value in auth.get('args',[]) if isinstance(value,str)):
                            command=json.dumps(str(sys.executable),ensure_ascii=False)
                            section=f'[model_providers.{PROVIDER}.auth]'
                            head,separator,tail=text.partition(section)
                            updated=head+separator+re.sub(r'(?m)^(\s*command\s*=\s*).+$',lambda match: match.group(1)+command,tail,count=1) if separator else text
                            if updated != text: atomic(profile,updated)
            if not detect_opencode(home):
                if args.offline:
                    print('Modo offline: Axurion OpenCode não instalado. Execute axurion install-opencode quando estiver online.', file=sys.stderr)
                else:
                    try: path,tag=opencode_install.install(home,launcher_bin(home))
                    except (OSError,ValueError,urllib.error.URLError,subprocess.TimeoutExpired,zipfile.BadZipFile,tarfile.TarError) as e:
                        raise CLIError(f'Gateway CLI instalado, mas falhou a instalação do Axurion OpenCode: {e}. Execute axurion install-opencode para tentar novamente.') from e
                    print(f'Axurion OpenCode instalado: {path} ({tag}).')
            if args.setup: setup(home,argparse.Namespace(url=None,model=None,effort=None,storage=args.storage,offline=args.offline))
            return 0
        if args.cmd=='update':
            if args.package and (args.check or args.beta or args.tag or args.rollback): raise CLIError('Pacote local não pode ser combinado com opções de atualização.')
            state=updater.read_state(home); target=home/'gateway-cli.pyz'; backup=home/'gateway-cli.pyz.bak'
            if args.rollback:
                if not backup.is_file(): raise CLIError('Nenhuma versão anterior disponível.')
                data=backup.read_bytes()
            elif args.package:
                data=args.package.expanduser().read_bytes()
            else:
                selected='beta' if args.beta else updater.effective_channel(state,__version__)
                release=updater.select_release(updater.releases(),selected,args.tag,prerelease_only=args.beta)
                tag=release['tag_name']
                if args.check:
                    print(f'Atualização disponível: {tag}' if updater.version_key(tag)>updater.version_key(__version__) else f'CLI atualizada ({__version__}).'); return 0
                if not args.tag and updater.version_key(tag)<=updater.version_key(__version__):
                    print(f'CLI atualizada ({__version__}); nenhum downgrade automático.'); return 0
                data=updater.package(release)
            private_dir(home)
            with tempfile.TemporaryDirectory(dir=home) as directory:
                candidate=Path(directory)/'gateway-cli.pyz'; candidate.write_bytes(data)
                previous=target.read_bytes() if target.exists() else None
                try:
                    with zipfile.ZipFile(candidate) as z:
                        if z.testzip() is not None or not {'__main__.py','gateway_cli/cli.py','gateway_cli/__init__.py'}.issubset(z.namelist()): raise CLIError('Pacote Axurion inválido.')
                except (OSError,zipfile.BadZipFile): raise CLIError('Pacote Axurion inválido.') from None
                # Preserve the previous rollback target if installation fails.
                old_backup=backup.read_bytes() if backup.exists() else None
                if previous is not None: atomic(backup,previous)
                try: _,launch=install_archive(home,candidate,preserve_launcher=True)
                except Exception:
                    try:
                        if previous is not None: atomic(target,previous)
                    finally:
                        if old_backup is None: backup.unlink(missing_ok=True)
                        else: atomic(backup,old_backup)
                    raise
            with zipfile.ZipFile(target) as z:
                match=re.search(r"__version__\s*=\s*['\"]([^'\"]+)",z.read('gateway_cli/__init__.py').decode('utf-8'))
            if not args.package and not args.rollback: state['channel']=updater.channel(tag)
            elif match: state['channel']=updater.channel(match.group(1))
            state.pop('available',None); state.pop('checked_at',None); atomic(home/'update.json',json.dumps(state,indent=2))
            print(f'Pacote atualizado: {launch} -- version: {match.group(1) if match else "unknown"}'); return 0
        if args.cmd=='install-opencode':
            path,tag=opencode_install.install(home,launcher_bin(home))
            print(f'Axurion OpenCode instalado: {path} ({tag}). Adicione {path.parent} ao PATH se necessário.')
            return 0
        if args.cmd=='setup': setup(home,args); return 0
        if args.cmd=='doctor':
            print(f'Python: {sys.version.split()[0]}\nConfiguração: {home}\nCofre disponível: {"sim" if keyring_backend() else "não"}')
            for name, adapter in HARNESSES.items():
                if args.harness and name != args.harness: continue
                configured = (codex_home()/'axurion.config.toml').is_file() if name == 'codex' else adapter.configured(home)
                exe = detect_opencode(home) if name == 'opencode' else adapter.detect()
                print(f'{adapter.display_name}: {exe or "não encontrado"}; integração: {"configurada" if configured else "ausente"}')
                if name == 'opencode' and exe:
                    try:
                        result=subprocess.run([exe,'--version'],capture_output=True,text=True,timeout=5)
                        print(f'  Executável selecionado: {"Axurion" if Path(exe).name.lower().startswith("axurion-opencode") else "OpenCode original (fallback)"}; versão: {result.stdout.strip() if result.returncode == 0 else "indisponível"}')
                    except (OSError,subprocess.TimeoutExpired): print('  Versão: indisponível')
            if not (home/'config.json').exists(): print('Execute axurion setup.'); return 0
            c=config(home); print(f'URL: {c["base_url"]}\nPerfil: {codex_home()/"axurion.config.toml"}')
            try: get_key(home,c); print('Chave: disponível')
            except CLIError: print('Chave: indisponível'); return 1
            return 0
        if args.cmd=='harnesses':
            for harness in HARNESSES.values():
                configured = ((codex_home()/'axurion.config.toml').is_file() if harness.name == 'codex' else harness.configured(home))
                exe = detect_opencode(home) if harness.name == 'opencode' else harness.detect()
                print(f'{harness.display_name}: {exe or "não encontrado"} | integração: {"configurada" if configured else "não configurada"}')
            return 0
        # Native and explicitly targeted OpenCode launches do not require a
        # Gateway profile. Inspect only identifiable options before config().
        probe = opencode_raw[1:] if opencode_raw and opencode_raw[:1] == ['--'] else opencode_raw
        initial = list(opencode_tokens(probe)) if probe is not None else []
        native = next((option for _, option in initial if option in OPENCODE_COMMANDS), None)
        external = any(option == '--server' or option in ('--standalone', '--no-standalone') and opencode_boolean(probe, index) is False for index, option in initial)
        c = {'model': DEFAULT_MODEL, 'effort': 'medium'} if native and native not in ('run', 'mini') or external else config(home)
        if args.cmd=='default':
            if args.harness:
                c['default_harness']=args.harness; save_config(home,c)
            print(c.get('default_harness','opencode'))
            return 0
        if args.cmd in ('model','effort'):
            if args.value is not None:
                c[args.cmd]=valid_model(args.value) if args.cmd=='model' else args.value
                profile=codex_home()/'axurion.config.toml'
                previous=profile.read_bytes() if profile.exists() else None
                if previous is not None:
                    check_profile(codex_home())
                    try: python=tomllib.loads(previous.decode('utf-8'))['model_providers'][PROVIDER]['auth']['command']
                    except (ValueError,KeyError,TypeError,UnicodeDecodeError): raise CLIError('Perfil Codex gerenciado inválido; execute axurion profile para corrigir.') from None
                    if not isinstance(python,str): raise CLIError('Interpretador do perfil Codex inválido.')
                    write_profile(home,c,python=python)
                try: save_config(home,c)
                except (OSError,CLIError):
                    if previous is not None: atomic(profile,previous)
                    raise
            print(c[args.cmd]); return 0
        if args.cmd=='_token': sys.stdout.write(get_key(home,c)); return 0
        if args.cmd=='config': print(json.dumps(c,indent=2,ensure_ascii=False)); return 0
        if args.cmd=='profile': print(write_profile(home,c)); return 0
        if args.cmd=='login':
            if c['storage']=='env': raise CLIError('Modo env: atualize AXURION_API_KEY no ambiente, ou reconfigure o armazenamento.')
            store_key(home,c['storage'],secret_prompt()); print('Chave atualizada.'); return 0
        if args.cmd=='logout':
            remove_key(home,c['storage']); print('Credencial armazenada removida. Limpe AXURION_API_KEY do ambiente se estiver definida. O token remoto não foi revogado.'); return 0
        if args.cmd=='dashboard':
            url=dashboard_url(c); print(url); webbrowser.open(url); return 0
        if args.cmd=='usage':
            if args.server: server_usage(c,args.json)
            else: show_usage(home,c,args.json)
            return 0
        if args.cmd in ('install', 'sync', 'uninstall'):
            names = ([args.harness] if args.harness else list(HARNESSES))
            if args.cmd == 'uninstall' and not args.harness:
                raise CLIError('Informe o harness a remover.')
            models = None
            catalogue_error = None
            if args.cmd != 'uninstall' and any(n in ('opencode', 'pi') for n in names):
                try:
                    result,_ = request(c,get_key(home,c),'/models')
                    models = parse_catalogue(result)
                    if not models: raise CLIError('Catálogo vazio.')
                except (CLIError, OSError, ValueError) as e:
                    catalogue_error = str(e)
            failed = False
            for name in names:
                adapter = HARNESSES[name]
                try:
                    if catalogue_error and name in ('opencode', 'pi') and args.cmd != 'uninstall':
                        raise CLIError(f'Catálogo indisponível: {catalogue_error}')
                    if args.cmd == 'uninstall':
                        if name == 'codex':
                            profile=codex_home()/'axurion.config.toml'
                            if profile.exists():
                                if not profile.read_text(encoding='utf-8').startswith((MARK, OLD_MARK)): raise CLIError('Perfil Codex não gerenciado.')
                                atomic(profile.with_name(f'axurion.config.{time.time_ns()}.bak'),profile.read_bytes()); profile.unlink()
                        else: adapter.uninstall(home,atomic)
                    elif name == 'codex': write_profile(home,c)
                    else: adapter.sync(home,c,models or [],atomic)
                    print(f'{adapter.display_name}: integração {"removida" if args.cmd == "uninstall" else "configurada"}.')
                    exe = detect_opencode(home) if name == 'opencode' else adapter.detect()
                    if args.cmd == 'install' and not exe: offer_harness_install(adapter)
                    elif not exe and args.cmd != 'uninstall': print(f'{adapter.display_name}: executável não encontrado.')
                except (CLIError, OSError, ValueError) as e:
                    failed=True; print(f'{adapter.display_name}: {e}',file=sys.stderr)
            return int(failed)
        selected = c.get('default_harness','opencode') if args.cmd in (None,'continue','resume') else args.cmd
        if selected in ('opencode','pi','claude','codex'):
            rest=([args.cmd] + ([args.session_id] if args.session_id else []) if args.cmd == 'resume' else
                  ['continue'] if args.cmd == 'continue' else list(getattr(args,'args',[])))
            # Classify native subcommands before wrapper flag translation or gateway setup.
            probe = rest[1:] if selected == 'opencode' and rest[:1] == ['--'] else rest
            classification = list(opencode_tokens(probe)) if selected == 'opencode' and probe[:1] not in (['continue'], ['resume']) else []
            native_command = next((option for _, option in classification if option in OPENCODE_COMMANDS), None)
            unknown = next((index for index, option in classification if option is None), None)
            if unknown is not None and native_command in (None, 'run', 'mini'):
                tail = probe[unknown+1:probe.index('--', unknown+1) if '--' in probe[unknown+1:] else len(probe)]
                if any(arg.split('=', 1)[0] in ('--auto', '--no-auto', '--yolo', '--no-yolo', '--dangerously-skip-permissions', '--no-dangerously-skip-permissions') for arg in tail):
                    raise CLIError('OpenCode: opção desconhecida torna --auto, --yolo ou --dangerously-skip-permissions ambíguo; remova-a.')
            if unknown is not None and native_command is None and (args.yolo or any(arg in OPENCODE_COMMANDS or arg == '--server' or arg.startswith('--server=') or arg == '--no-standalone' or arg.startswith('--standalone=') for arg in probe[unknown+1:probe.index('--', unknown+1) if '--' in probe[unknown+1:] else len(probe)])):
                raise CLIError('OpenCode: opção desconhecida torna o comando, --server, --standalone ou --yolo ambíguo.')
            if selected == 'opencode' and native_command and native_command not in ('run', 'mini'):
                if args.yolo: raise CLIError('OpenCode: --yolo do wrapper não é suportado neste subcomando nativo.')
                exe = choose_opencode(home)
                env = os.environ.copy(); env.pop('AXURION_API_KEY', None)
                if any(arg == '--server' or arg.startswith('--server=') or arg == '--no-standalone' or arg.startswith('--standalone=') for arg in probe[:probe.index('--') if '--' in probe else len(probe)]):
                    print('Aviso: servidor controla credencial, provider, modelo e plugins; Gateway não injeta configuração nem credencial.', file=sys.stderr)
                status = subprocess.call([exe, *probe], env=env)
                return 128 - status if status < 0 else status
            # Wrapper overrides apply only to managed launches; native commands
            # above retain their entire original prefix unchanged.
            if selected == 'opencode' and opencode_raw is not None and rest[:1] != ['--']:
                prefix = []
                i = 0
                while i < len(rest) and rest[i].startswith('-') and rest[i] != '--':
                    token = rest[i]; option = token.split('=', 1)[0]
                    if option in ('--model', '--effort', '--agent'):
                        if '=' in token:
                            value = token.split('=', 1)[1]
                        elif i + 1 < len(rest) and not rest[i+1].startswith('-'):
                            i += 1; value = rest[i]
                        else:
                            raise CLIError(f'OpenCode: {option} exige um valor.')
                        if option == '--model' and not value:
                            raise CLIError('OpenCode: --model exige um valor não vazio.')
                        if option == '--effort' and value not in EFFORTS:
                            raise CLIError(f'OpenCode: --effort deve ser um de {", ".join(EFFORTS)}.')
                        setattr(args, option[2:], value)
                    else:
                        prefix.append(token)
                        if option in OPENCODE_VALUES and '=' not in token and i + 1 < len(rest) and not rest[i+1].startswith('-'):
                            i += 1; prefix.append(rest[i])
                        elif option in OPENCODE_SWITCHES and '=' not in token and i + 1 < len(rest) and rest[i+1] in ('true', 'false', 'yes', 'no', 'on', 'off', '1', '0', 'y', 'n'):
                            i += 1; prefix.append(rest[i])
                        elif option not in OPENCODE_VALUES and option not in OPENCODE_SWITCHES and not option.startswith('--no-'):
                            i += 1; break
                    i += 1
                rest = prefix + rest[i:]
            # Strip wrapper permission flag before recognizing simplified resume forms.
            boundary=next((index for index, option in opencode_tokens(rest) if option == '--'), len(rest)) if selected == 'opencode' else (rest.index('--') if '--' in rest else len(rest))
            before=rest[:boundary]
            if selected == 'opencode':
                filtered=[]; wrapper_flags=set(); i=0; native_command=None
                while i < len(before):
                    token=before[i]; option=token.split('=', 1)[0]
                    if token == '--yolo' and i + 1 < len(before) and before[i+1] in ('true', 'false', 'yes', 'no', 'on', 'off', '1', '0', 'y', 'n'):
                        filtered.extend(before[i:i+2]); i += 1
                    elif token in ('--yolo', '--no-orchestrator'):
                        wrapper_flags.add(token)
                    else:
                        filtered.append(token)
                        if native_command is None and token in ('run', 'mini'): native_command=token
                        values=OPENCODE_VALUES | (OPENCODE_RUN_VALUES if native_command == 'run' else OPENCODE_MINI_VALUES if native_command == 'mini' else set())
                        switches=OPENCODE_SWITCHES | (OPENCODE_RUN_SWITCHES if native_command == 'run' else OPENCODE_MINI_SWITCHES if native_command == 'mini' else set())
                        negative=option.startswith('--no-') and '--' + option[5:] in switches
                        if native_command == 'run' and token == '-cf':
                            if i + 1 < len(before) and not before[i+1].startswith('-'):
                                i += 1; filtered.append(before[i])
                        elif token.startswith('-') and option not in values and option not in switches and not negative:
                            if native_command in ('run', 'mini') and '--yolo' in before[i+1:]:
                                raise CLIError('OpenCode: --yolo após opção desconhecida é ambíguo; mova --yolo antes do subcomando ou use -- para argumentos nativos.')
                            filtered.extend(before[i+1:]); break
                        if option in values and '=' not in token and i + 1 < len(before) and not before[i+1].startswith('-'):
                            i += 1; filtered.append(before[i])
                        elif (option in switches or negative) and option not in ('--worktree', '-w') and '=' not in token and i + 1 < len(before) and before[i+1] in ('true', 'false', 'yes', 'no', 'on', 'off', '1', '0', 'y', 'n'):
                            i += 1; filtered.append(before[i])
                    i += 1
                yolo=args.yolo or '--yolo' in wrapper_flags
                no_orchestrator=args.no_orchestrator or '--no-orchestrator' in wrapper_flags
                rest=filtered + rest[boundary:]
            else:
                yolo=args.yolo or '--yolo' in before
                no_orchestrator=args.no_orchestrator
                rest=[x for x in before if x != '--yolo'] + rest[boundary:]
            resume = bool(rest and rest[0] in ('continue','resume'))
            if resume:
                action=rest[0]; session=rest[1] if action == 'resume' and len(rest)>1 and not rest[1].startswith('-') else None
                extra=rest[2:] if session else rest[1:]
                if selected == 'codex': rest=['resume', *(['--last'] if action == 'continue' and '--last' not in extra else [session] if session else []), *extra]
                elif selected == 'opencode':
                    if action == 'resume' and not session:
                        print('OpenCode: abra /sessions na interface para selecionar uma sessão.',file=sys.stderr)
                        rest=extra
                    else: rest=(['--continue'] if action == 'continue' else ['--session',session])+extra
                elif selected == 'pi': rest=(['--continue'] if action == 'continue' else ['--session',session] if session else ['--resume'])+extra
                else: rest=(['--continue'] if action == 'continue' else ['--resume',session] if session else ['--resume'])+extra
            if rest[:1]==['--']: rest=rest[1:]
            if selected == 'opencode' and hasattr(args, 'agent'): rest=['--agent', args.agent, *rest]
            resume = resume or native_resume(selected, rest)
            if yolo and selected=='pi': raise CLIError('Pi: --yolo não é suportado; não há opção nativa equivalente verificada.')
            flags={'opencode':'--auto','codex':'--dangerously-bypass-approvals-and-sandbox','claude':'--dangerously-skip-permissions'}
            if yolo:
                flag=flags[selected]
                tokens=list(opencode_tokens(rest)) if selected == 'opencode' else []
                native = next(((index, option) for index, option in tokens if option in ('run', 'mini')), None)
                if selected == 'opencode' and native is None and any(option is None for _, option in tokens):
                    raise CLIError('OpenCode: --yolo não pode ser aplicado com argumentos nativos ambíguos; especifique o subcomando antes das opções desconhecidas.')
                if native and native[1] == 'mini':
                    raise CLIError('OpenCode mini: --yolo não é suportado pelo subcomando nativo.')
                auto = [(index, option) for index, option in tokens if option in ('--auto', '--no-auto')]
                if selected == 'opencode' and any(option in ('--auto', '--no-auto', '--yolo', '--no-yolo', '--dangerously-skip-permissions', '--no-dangerously-skip-permissions') and opencode_boolean(rest, index) is not True for index, option in tokens):
                    raise CLIError('OpenCode: --yolo conflita com --auto ou opção de permissão falsa ou inválida; escolha uma política de permissão.')
                if native and native[1] == 'run':
                    if not any(index > native[0] for index, _ in auto): rest.insert(native[0] + 1, flag)
                elif selected == 'opencode':
                    if not auto: rest.insert(0, flag)
                elif flag not in rest: rest.insert(0,flag)
        if selected in ('opencode','pi','claude'):
            adapter=HARNESSES[selected]
            exe=choose_opencode(home) if selected == 'opencode' else adapter.detect()
            if not exe:
                offer_harness_install(adapter)
                exe=adapter.detect()
                if not exe: raise CLIError(f'{adapter.display_name} não encontrado; nenhum outro harness foi iniciado.')
            model=valid_model(args.model if args.model is not None else c['model']); effort=args.effort if args.effort is not None else c['effort']
            resume_options = list(opencode_tokens(rest)) if selected == 'opencode' and resume else []
            native_index = next((index for index, option in resume_options if option in ('run', 'mini')), None)
            if selected == 'opencode' and resume and (args.effort is not None or args.model is not None or any(option in ('--model', '-m', '--effort') and (native_index is None or index < native_index or option == '--effort') for index, option in resume_options)):
                raise CLIError('OpenCode: selecione modelo e variante na sessão com /models; overrides pela CLI não são suportados na retomada.')
            if selected == 'pi':
                if args.effort: raise CLIError('Pi: níveis de reasoning não foram verificados; omita --effort para iniciar sem thinking.')
                if not resume: print('Pi: thinking desativado; roteamento por effort não está verificado.', file=sys.stderr)
                command=([exe, *(['--model',args.model] if args.model else []), *rest] if resume else
                         [exe,'--provider','axurion','--model',model,'--thinking','off',*rest])
            elif selected == 'claude':
                if (not resume or args.model) and not model.lower().startswith('claude-'): raise CLIError('Claude Code exige um ID de modelo Claude explícito; compatibilidade do gateway não verificada.')
                command=([exe, *(['--model',model] if args.model else []), *(['--effort',effort] if args.effort else []), *rest] if resume else adapter.command(exe,model,effort,rest))
            else:
                tokens = list(opencode_tokens(rest))
                ambiguous = next((index for index, option in tokens if option is None), None)
                if ambiguous is not None and any(arg == '--server' or arg.startswith('--server=') or arg == '--no-standalone' or arg.startswith('--standalone=') for arg in rest[ambiguous+1:rest.index('--', ambiguous+1) if '--' in rest[ambiguous+1:] else len(rest)]):
                    raise CLIError('OpenCode: opção desconhecida torna --server ou --standalone ambíguo; remova-a.')
                options = [option for _, option in tokens]
                standalone = [opencode_boolean(rest, index) for index, option in tokens if option in ('--standalone', '--no-standalone')]
                if None in standalone or len(standalone) > 1 or ('--server' in options and True in standalone):
                    raise CLIError('OpenCode: opções --server e --standalone inválidas ou conflitantes.')
                command = [exe, *([] if any(option in options for option in ('--server', '--standalone', '--no-standalone')) else ['--standalone']), *rest]
            remote = False
            shared = False
            if selected == 'opencode':
                tokens = list(opencode_tokens(rest))
                remote = any(option == '--server' for _, option in tokens)
                shared = any(option in ('--standalone', '--no-standalone') and opencode_boolean(rest, index) is False for index, option in tokens)
                if (remote or shared) and (args.model is not None or args.effort is not None):
                    raise CLIError('OpenCode: --model e --effort do wrapper não são suportados com servidor explícito ou sem isolamento; configure modelo e variante no servidor.')
                if remote:
                    print('Aviso: servidor explícito: credencial, provider, modelo e plugins devem estar configurados no servidor; o cliente não os configura nem envia a credencial automaticamente.', file=sys.stderr)
                elif shared:
                    print('Aviso: sem isolamento explícito: Gateway não injeta credencial, provider, modelo ou plugins; configure-os no servidor existente ou em eventual novo servidor privado ou compartilhado.', file=sys.stderr)
            axurion_opencode = selected == 'opencode' and Path(exe).name.lower().startswith('axurion-opencode')
            if not (remote or shared) and not adapter.configured(home):
                if not sys.stdin.isatty() or input(f'Configurar integração {adapter.display_name} agora? [S/n] ').strip().lower() not in ('', 's', 'sim', 'y', 'yes'):
                    raise CLIError(f'Integração não configurada. Execute axurion install {selected}.')
                models = []
                if selected in ('opencode', 'pi'):
                    models=parse_catalogue(request(c,get_key(home,c),'/models')[0])
                adapter.sync(home,c,models,atomic)
                if not adapter.configured(home): raise CLIError('Integração não pôde ser configurada.')
            env=os.environ.copy(); key=None if remote or shared else get_key(home,c)
            if remote or shared: env.pop('AXURION_API_KEY', None)
            if selected == 'opencode' and Path(exe).name.lower().startswith('axurion-opencode'):
                env['OPENCODE_DISABLE_AUTOUPDATE']='1'
            if selected == 'claude':
                env['ANTHROPIC_BASE_URL']=adapter.base_url(c['base_url']); env['ANTHROPIC_AUTH_TOKEN']=key
                env.pop('ANTHROPIC_API_KEY',None)
            elif key is not None: env['AXURION_API_KEY']=key

            if selected == 'opencode' and not (remote or shared):
                try:
                    overrides = jsonc.loads(env.get('OPENCODE_CONFIG_CONTENT') or '{}')
                except ValueError:
                    overrides = None
                    print('Aviso: OPENCODE_CONFIG_CONTENT inválido; configuração preservada, Orchestrator desativado.', file=sys.stderr)
                if overrides is not None:
                    if not resume or args.model:
                        overrides['model'] = f'axurion/{model}'
                    if not resume or args.effort:
                        candidate = json.loads(json.dumps(overrides))
                        try:
                            model_config = candidate.setdefault('providers', {}).setdefault('axurion', {}).setdefault('models', {}).setdefault(model, {})
                            model_config.setdefault('body', {})['reasoning_effort'] = effort
                            overrides = candidate
                        except (AttributeError, TypeError):
                            print('Aviso: configuração inline de modelo conflitante; preservada.', file=sys.stderr)
                    if axurion_opencode and not no_orchestrator:
                        try:
                            directory = opencode_directory(rest)
                            catalogue = parse_catalogue(request(c, key, '/models')[0])
                            if not any(item.id == model for item in catalogue):
                                raise ValueError(f'modelo selecionado {model} não confirmado no catálogo')
                            orchestrator_config(home, env, overrides, resume or '--agent' in opencode_options(rest), directory, model)
                        except (CLIError, ValueError, OSError, urllib.error.URLError, zipfile.BadZipFile) as e:
                            print(f'Aviso: Orchestrator indisponível ({e}); lançamento legado preservado.', file=sys.stderr)
                    if not resume or args.model or args.effort or overrides != jsonc.loads(env.get('OPENCODE_CONFIG_CONTENT') or '{}'):
                        env['OPENCODE_CONFIG_CONTENT'] = json.dumps(overrides)
            if yolo or (selected == 'opencode' and any(option in ('--auto', '--yolo', '--dangerously-skip-permissions') and opencode_boolean(rest, index) is True for index, option in opencode_tokens(rest))):
                detail={'opencode':'permissões não negadas explicitamente serão aprovadas automaticamente', 'claude':'verificações de permissão serão ignoradas'}[selected]
                print(f'Aviso: YOLO ativo — {detail}; políticas e restrições externas permanecem aplicáveis.',file=sys.stderr)
            status = subprocess.call(command,env=env)
            return 128 - status if status < 0 else status
        key=get_key(home,c)
        if selected=='codex':
            exe=shutil.which('codex')
            if not exe: raise CLIError('Codex CLI não encontrado no PATH.')
            effort=args.effort or c['effort']
            # Prevent accidental alternate profile/provider overrides by normal options; advanced Codex flags are user's responsibility.
            if not (codex_home()/'axurion.config.toml').exists(): write_profile(home,c)
            if yolo: print('Aviso: YOLO ativo — aprovações e sandbox do Codex desabilitados; restrições externas permanecem aplicáveis.',file=sys.stderr)
            if resume:
                overrides=([ '-c',f'model_reasoning_effort="{effort}"'] if args.effort else []) + (['-m',valid_model(args.model)] if args.model else [])
                return subprocess.call([exe,'--profile','axurion',*overrides,*rest])
            return subprocess.call([exe,'--profile','axurion','-c',f'model_reasoning_effort="{effort}"','-m',valid_model(args.model or c['model']),*rest])
        if args.cmd in ('models','status'):
            result,ms=request(c,key,'/models'); ids=model_ids(result)
            data={'status':'ok','latency_ms':ms,'models':ids,'configured_model_available':c['model'] in ids}
            if args.json: print(json.dumps(data,indent=2,ensure_ascii=False))
            elif args.cmd=='models': print('\n'.join(ids) or '(nenhum modelo)')
            else: print(f'Gateway acessível ({ms} ms). {len(ids)} modelos. Modelo configurado listado: {data["configured_model_available"]}. Nenhuma inferência realizada.')
            return 0
        if args.cmd=='test':
            model=valid_model(args.model or c['model']); effort=args.effort or c['effort']
            if not args.yes:
                if not sys.stdin.isatty() or input(f'Enviar teste de inferência ({model}, {effort})? [s/N] ').strip().lower() not in ('s','sim','y','yes'): print('Cancelado. Nenhuma inferência.'); return 0
            if args.protocol=='chat':
                path='/chat/completions'; body={'model':model,'reasoning_effort':effort,'messages':[{'role':'user','content':'Responda apenas OK.'}],'stream':False}
            else:
                path='/responses'; body={'model':model,'reasoning':{'effort':effort},'input':'Responda apenas OK.','stream':False,'store':False}
            result,ms=request(c,key,path,body,60,'axurion-probe-'+uuid.uuid4().hex)
            if not isinstance(result,dict) or result.get('error'): raise CLIError('Resposta de inferência inesperada.')
            append_usage(home,c,result,ms,model,effort)
            # Never print request headers or raw responses.
            u=result.get('usage') or {}; print(f'Inferência respondeu ({ms} ms); modelo virtual: {model}; reasoning: {effort}; tokens reportados: {u.get("total_tokens","indisponível")}. Confira modelo real no painel.')
            return 0
        return 2
    except (CLIError,OSError,ValueError,urllib.error.URLError,subprocess.TimeoutExpired,zipfile.BadZipFile,tarfile.TarError) as e:
        print(f'Erro: {e}',file=sys.stderr); return 1
    except (KeyboardInterrupt,EOFError): print('\nCancelado.',file=sys.stderr); return 130
