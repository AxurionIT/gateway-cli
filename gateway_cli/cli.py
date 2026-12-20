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

from . import __version__, updater, opencode_auth, opencode_install, orchestrator_kit, slim
from .harnesses import jsonc
from .core.model_registry import parse_catalogue
from .harnesses import HARNESSES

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
    return Path(os.environ.get('AXURION_HOME') or (Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Axurion' if os.name == 'nt' else Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home()/'.config'))) / 'axurion')).expanduser().resolve()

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
    binary = 'opencode.exe' if os.name == 'nt' else 'opencode'
    for folder in (launcher_bin(home), Path.home()/'.opencode/bin'):
        candidate = folder / binary
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None

def ensure_opencode(home):
    exe = detect_opencode(home)
    if exe: return exe
    if not sys.stdin.isatty() or input('OpenCode não encontrado. Instalar o OpenCode oficial? [S/n] ').strip().lower() not in ('', 's', 'sim', 'y', 'yes'):
        return None
    print('Baixando OpenCode oficial…')
    path, tag = opencode_install.install(home, launcher_bin(home))
    print(f'OpenCode instalado: {tag}')
    return str(path)

def choose_opencode(home):
    exe = ensure_opencode(home)
    if not exe: raise CLIError('OpenCode ausente. Execute axurion install-opencode.')
    return exe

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
    return 'file'

def offer_harness_install(adapter):
    if adapter.detect(): return True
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

def sync_opencode(home, c, models, exe, key):
    version = HARNESSES['opencode'].sync(home, c, models, atomic, exe=exe)
    if c['storage'] != 'env' and not os.environ.get('AXURION_API_KEY'):
        opencode_auth.sync(home, exe, version, key, atomic)
    return version

def setup(home,args):
    old=config(home) if (home/'config.json').exists() else None
    raw=args.url or (input(f'Base URL [{old["base_url"] if old else DEFAULT_URL}]: ').strip() or (old['base_url'] if old else DEFAULT_URL))
    c={'base_url':normalize_url(raw),'model':valid_model(args.model or (old['model'] if old else DEFAULT_MODEL)), 'effort':args.effort or (old['effort'] if old else 'medium'), 'storage':choose_storage(args.storage,old['storage'] if old else None)}
    if old and 'default_harness' in old: c['default_harness']=old['default_harness']
    online = sys.stdin.isatty() and not getattr(args, 'offline', False)
    exe = ensure_opencode(home) if online else None
    if c['storage']=='env':
        print('Modo env: defina AXURION_API_KEY no ambiente antes de usar o gateway.')
    else:
        if c['storage']=='file': print('Aviso: chave local NÃO criptografada; protegida pelas permissões do usuário.')
        key = secret_prompt()
    if online:
        if c['storage'] == 'env': key = get_key(home, c)
        elif os.environ.get('AXURION_API_KEY') and os.environ['AXURION_API_KEY'] != key:
            raise CLIError('AXURION_API_KEY sobrescreveria a chave digitada. Remova a variável e repita o setup.')
        models = parse_catalogue(request(c, key, '/models')[0])
        if not models:
            raise CLIError('Catálogo vazio. Confira as permissões da chave no gateway e repita axurion setup.')
        if c['model'] not in {m.id for m in models}:
            if args.model: raise CLIError('Modelo solicitado ausente no catálogo.')
            available = [m.id for m in models]
            if len(available) == 1:
                c['model'] = available[0]
            else:
                print('Modelo padrão indisponível. Modelos disponíveis: ' + ', '.join(available))
                c['model'] = input('Modelo: ').strip()
                if c['model'] not in available:
                    raise CLIError('Modelo ausente no catálogo. Execute axurion setup.')

    if old and (old['base_url'] != c['base_url'] or c['storage'] == 'env' or not exe):
        opencode_auth.remove(home, detect_opencode(home))
    if c['storage'] != 'env':
        store_key(home,c['storage'],key)
    save_config(home,c)
    try: write_profile(home,c)
    except (CLIError, OSError) as e:
        print(f'Codex não configurado: {e}. As demais integrações continuam disponíveis.',file=sys.stderr)
    if old and old['storage']!=c['storage']:
        try: remove_key(home,old['storage'])
        except CLIError as e: print('Aviso: remova a credencial antiga manualmente: '+str(e),file=sys.stderr)
    if online and exe:
        adapter = HARNESSES['opencode']
        version = sync_opencode(home, c, models, exe, key)
        slim.offer_after_setup(exe, version, adapter, c, atomic)
        command = 'axurion' if c.get('default_harness', 'opencode') == 'opencode' else 'axurion opencode'
        print(f'Pronto! Execute {command} para abrir o OpenCode com axurion/{c["model"]}.')
    else:
        print('Execute axurion install opencode para concluir a integração.')
    print('Nenhuma inferência realizada.')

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
    p.add_argument('--yolo',action='store_true',help='Ativar aprovações automáticas nativas somente nesta sessão (reduz proteções).')
    p.add_argument('--no-orchestrator',action='store_true',help='Desativar integração automática do Orchestrator nesta execução.')
    sp=p.add_subparsers(dest='cmd')
    s=sp.add_parser('setup',help='Configurar URL, chave e perfil Codex'); s.add_argument('--url'); s.add_argument('--model'); s.add_argument('--effort',choices=EFFORTS); s.add_argument('--storage',choices=('keyring','file','env'))
    s=sp.add_parser('install',help='Instalar launcher ou integrar harness'); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES)); s.add_argument('--all',action='store_true'); s.add_argument('--setup',action='store_true'); s.add_argument('--offline',action='store_true'); s.add_argument('--storage',choices=('keyring','file','env')); s.add_argument('--refresh-launcher',action='store_true',help=argparse.SUPPRESS)
    s=sp.add_parser('default',help='Mostrar ou alterar harness padrão'); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES))
    sp.add_parser('harnesses',help='Detectar harnesses no PATH')
    s=sp.add_parser('model',help='Mostrar ou alterar modelo padrão'); s.add_argument('value',nargs='?')
    s=sp.add_parser('effort',help='Mostrar ou alterar reasoning padrão'); s.add_argument('value',nargs='?',choices=EFFORTS)
    s=sp.add_parser('slim', help='Instalar o Slim e ativar o preset global Axurion no OpenCode')
    s.add_argument('--helium', action='store_true', help='Delegar implementações ao Gemini Helium High via agy acp, com Fixer como alternativa')
    for role in slim.ROLES:
        s.add_argument('--' + role, metavar='MODELO', help=f'Modelo Axurion para {role}')
    sp.add_parser('install-opencode',help='Instalar o OpenCode oficial')
    for name in ('plugin', 'mcp'):
        s=sp.add_parser(name,help=f'Repassar comandos {name} ao OpenCode'); s.add_argument('args',nargs=argparse.REMAINDER)
    s=sp.add_parser('continue',help='Retomar a última sessão do harness padrão'); s.add_argument('--no-orchestrator',action='store_true',default=argparse.SUPPRESS)
    s=sp.add_parser('resume',help='Selecionar ou retomar sessão do harness padrão'); s.add_argument('session_id',nargs='?'); s.add_argument('--no-orchestrator',action='store_true',default=argparse.SUPPRESS)
    for command in ('sync', 'uninstall'):
        s=sp.add_parser(command); s.add_argument('harness',nargs='?',choices=tuple(HARNESSES))
    for name in ('opencode', 'pi', 'claude'):
        s=sp.add_parser(name,description='Iniciar harness; use continue ou resume [ID] para retomada nativa.'); s.add_argument('--model',default=argparse.SUPPRESS); s.add_argument('--effort',choices=EFFORTS,default=argparse.SUPPRESS); s.add_argument('--yolo',action='store_true',default=argparse.SUPPRESS,help='Ativar aprovações automáticas nativas nesta sessão.'); s.add_argument('args',nargs=argparse.REMAINDER)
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
    # Recognize only options whose arity is known; an unknown option may consume
    # the next token, so guessing past it could mistake a value for a flag.
    values = {
        'codex': {'-c', '--config', '-m', '--model', '-p', '--profile', '-C', '--cd', '-s', '--sandbox', '-a', '--ask-for-approval', '--enable', '--disable', '--remote', '--remote-auth-token-env', '--local-provider', '--add-dir'},
        'opencode': {'--server', '--prompt', '--log-level', '--agent'},
        'pi': {'--provider', '--model', '--thinking', '--mode', '--session-dir', '--agent-dir', '--system-prompt', '--append-system-prompt', '-e', '--extension'},
        'claude': {'--model', '--effort', '--system-prompt', '--append-system-prompt', '--settings', '--permission-mode', '--session-id', '--agent', '-n', '--name'},
    }
    switches = {
        'codex': {'--search', '--oss', '--no-alt-screen', '--no-daemon', '--strict-config', '--worktree', '--dangerously-bypass-approvals-and-sandbox'},
        'opencode': {'--standalone', '--auto', '--print-logs'},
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
    values = {'--server', '--prompt', '--log-level', '--agent', '--session', '-s'}
    switches = {'--standalone', '--auto', '--print-logs', '--continue', '-c', '--yolo', '--dangerously-skip-permissions'}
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
            if not positional and arg in ('run', 'mini'):
                raise ValueError('subcomando OpenCode; integração automática não aplicada')
            directory = Path(arg).resolve()
        else:
            raise ValueError('múltiplos argumentos posicionais; diretório não identificado')
        i += 1
    return directory or Path.cwd()


def orchestrator_config(home, env, overrides, resume, directory, model):
    # Inline config has highest precedence, so inspect the usual file sources
    # before choosing a default or adding a potentially duplicate plugin.
    directories = [Path('/Library/Application Support/opencode') if sys.platform == 'darwin' else Path(os.environ.get('ProgramData', 'C:/ProgramData'))/'opencode' if os.name == 'nt' else Path('/etc/opencode'),
                   (Path(os.environ['XDG_CONFIG_HOME']) if 'XDG_CONFIG_HOME' in os.environ else Path.home()/'.config')/'opencode']
    if env.get('OPENCODE_CONFIG_DIR'): directories.append(Path(env['OPENCODE_CONFIG_DIR']).expanduser())
    for parent in (directory, *directory.parents):
        directories.extend([parent, parent/'.opencode'])
    paths = [directory/name for directory in directories for name in ('opencode.json', 'opencode.jsonc')]
    # Project IDs belong to OpenCode and can depend on its database and VCS.
    # Conservatively inspect every personal overlay instead of guessing the ID.
    overlays = (Path(env['XDG_CONFIG_HOME']) if 'XDG_CONFIG_HOME' in env else Path.home()/'.config')/'opencode'/'project'
    if overlays.is_dir():
        paths.extend(path/name for path in overlays.iterdir() if path.is_dir() for name in ('opencode.json', 'opencode.jsonc'))
    if env.get('OPENCODE_CONFIG'): paths.append(Path(env['OPENCODE_CONFIG']).expanduser())
    configs = [overrides]
    for path in paths:
        if path.is_file(): configs.append(jsonc.loads(path.read_text(encoding='utf-8')))
    for config in configs:
        for key in ('plugin', 'plugins'):
            plugins = config.get(key, [])
            if not isinstance(plugins, list): raise ValueError('lista de plugins inválida')
            for plugin in plugins:
                package = plugin.get('package', '') if isinstance(plugin, dict) else plugin[0] if isinstance(plugin, list) and plugin else plugin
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
    if raw[:1] == ['_helium-acp'] and len(raw) == 2:
        from .helium import run
        return run(raw[1])
    offset = passthrough_offset(raw)
    if offset is not None:
        # Validate only CLI-owned options; remaining tokens belong upstream.
        build_parser().parse_args([*raw[:offset], raw[offset]])
        try:
            parsed = build_parser().parse_args([*raw[:offset], raw[offset]])
            home = (parsed.home or app_home()).expanduser().resolve()
            exe = detect_opencode(home)
            if not exe: raise CLIError('OpenCode ausente. Execute axurion install-opencode.')
            status = subprocess.call([exe, *raw[offset:]])
            return 128 - status if status < 0 else status
        except (CLIError, OSError) as e:
            print(f'Erro: {e}', file=sys.stderr); return 1
    args=build_parser().parse_args(raw); home=(args.home or app_home()).expanduser().resolve()
    try:
        if args.cmd=='_update_check':
            updater.background_worker(home,__version__,atomic); return 0
        if args.cmd not in ('update','_token','install','setup'): updater.background(home,__version__,atomic)
        if args.cmd=='install' and not args.harness and not args.all:
            _,launch=install_archive(home,preserve_launcher=not args.refresh_launcher)
            if os.environ.get('AXURION_NO_PATH_EDIT') == '1':
                print(f'Comando instalado: {launch}')
            elif os.name == 'nt':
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
                    except OSError as e:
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
                release=updater.select_release(updater.releases(),selected,args.tag)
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
                    if previous is not None: atomic(target,previous)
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
            if detect_opencode(home):
                print('OpenCode já instalado.'); return 0
            path,tag=opencode_install.install(home,launcher_bin(home))
            print(f'OpenCode instalado: {path} ({tag}). Adicione {path.parent} ao PATH se necessário.')
            return 0
        if args.cmd=='setup': setup(home,args); return 0
        if args.cmd=='doctor':
            print(f'Gateway CLI: {__version__}\nConfiguração: {home}\nCofre disponível: {"sim" if keyring_backend() else "não"}')
            for name, adapter in HARNESSES.items():
                if args.harness and name != args.harness: continue
                configured = (codex_home()/'axurion.config.toml').is_file() if name == 'codex' else adapter.configured(home)
                exe = detect_opencode(home) if name == 'opencode' else adapter.detect()
                print(f'{adapter.display_name}: {exe or "não encontrado"}; integração: {"configurada" if configured else "ausente"}')
                if name == 'opencode' and exe:
                    try:
                        result=subprocess.run([exe,'--version'],capture_output=True,text=True,timeout=5)
                        print(f'  Executável selecionado: {"Axurion" if Path(exe).name.lower().startswith("axurion-opencode") else "OpenCode oficial"}; versão: {result.stdout.strip() if result.returncode == 0 else "indisponível"}')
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
        c=config(home)
        if args.cmd=='slim':
            adapter = HARNESSES['opencode']
            exe = detect_opencode(home)
            if (adapter.version(exe) or ()) < slim.MIN_VERSION:
                raise CLIError('Slim exige OpenCode 2.4.3 ou mais recente.')
            if (not adapter.configured(home) or adapter.section(home) != 'providers'
                    or not adapter.matches_endpoint(home, c['base_url'])):
                raise CLIError('Execute axurion sync opencode antes de configurar o Slim.')
            choices = {r: getattr(args, r) for r in slim.ROLES if getattr(args, r) is not None}
            bridge = None
            if args.helium:
                agy = shutil.which('agy')
                if not agy:
                    raise CLIError('Antigravity CLI ausente. Instale agy e confira agy models.')
                archive = archive_path()
                bridge = [sys.executable, *([str(archive)] if archive else ['-m','gateway_cli']), '_helium-acp', agy]
            slim.configure(exe, adapter, c, atomic, choices, bridge=bridge)
            return 0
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
            key = secret_prompt()
            adapter = HARNESSES['opencode']
            if adapter.configured(home) and adapter.matches_endpoint(home, c['base_url']):
                exe = detect_opencode(home)
                opencode_auth.sync(home, exe, adapter.version(exe), key, atomic)
            store_key(home,c['storage'],key); print('Chave atualizada.'); return 0
        if args.cmd=='logout':
            opencode_auth.remove(home, detect_opencode(home))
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
                    catalogue_key = get_key(home,c)
                    result,_ = request(c,catalogue_key,'/models')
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
                        else:
                            if name == 'opencode':
                                opencode_auth.remove(home, detect_opencode(home))
                            adapter.uninstall(home,atomic)
                    elif name == 'opencode':
                        exe = choose_opencode(home) if args.cmd == 'install' else detect_opencode(home)
                        version = sync_opencode(home, c, models, exe, catalogue_key)
                        if args.cmd == 'install' and args.harness == 'opencode':
                            slim.offer_after_setup(exe, version, adapter, c, atomic)
                    elif name == 'codex': write_profile(home,c)
                    else: adapter.sync(home,c,models or [],atomic)
                    print(f'{adapter.display_name}: integração {"removida" if args.cmd == "uninstall" else "configurada"}.')
                    exe = detect_opencode(home) if name == 'opencode' else adapter.detect()
                    if args.cmd == 'install' and not exe and name != 'opencode': offer_harness_install(adapter)
                    elif not exe and args.cmd != 'uninstall': print(f'{adapter.display_name}: executável não encontrado.')
                except (CLIError, OSError, ValueError) as e:
                    failed=True; print(f'{adapter.display_name}: {e}',file=sys.stderr)
            return int(failed)
        selected = c.get('default_harness','opencode') if args.cmd in (None,'continue','resume') else args.cmd
        if selected in ('opencode','pi','claude','codex'):
            rest=([args.cmd] + ([args.session_id] if args.session_id else []) if args.cmd == 'resume' else
                  ['continue'] if args.cmd == 'continue' else list(getattr(args,'args',[])))
            # Strip wrapper permission flag before recognizing simplified resume forms.
            boundary=rest.index('--') if '--' in rest else len(rest)
            before=rest[:boundary]; yolo=args.yolo or '--yolo' in before
            no_orchestrator=args.no_orchestrator or (selected == 'opencode' and '--no-orchestrator' in before)
            rest=[x for x in before if x != '--yolo' and not (selected == 'opencode' and x == '--no-orchestrator')] + rest[boundary:]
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
                if flag not in rest: rest.insert(0,flag)
        if selected in ('opencode','pi','claude'):
            adapter=HARNESSES[selected]
            exe=choose_opencode(home) if selected == 'opencode' else adapter.detect()
            if not exe:
                offer_harness_install(adapter)
                exe=adapter.detect()
                if not exe: raise CLIError(f'{adapter.display_name} não encontrado; nenhum outro harness foi iniciado.')
            model=valid_model(args.model or c['model']); effort=args.effort or c['effort']
            if selected == 'opencode' and resume and (args.effort or args.model):
                raise CLIError('OpenCode: selecione modelo e variante na sessão com /models; overrides pela CLI não são suportados na retomada.')
            if selected == 'pi':
                if args.effort: raise CLIError('Pi: níveis de reasoning não foram verificados; omita --effort para iniciar sem thinking.')
                if not resume: print('Pi: thinking desativado; roteamento por effort não está verificado.', file=sys.stderr)
                command=([exe, *(['--model',args.model] if args.model else []), *rest] if resume else
                         [exe,'--provider','axurion','--model',model,'--thinking','off',*rest])
            elif selected == 'claude':
                if (not resume or args.model) and not model.lower().startswith('claude-'): raise CLIError('Claude Code exige um ID de modelo Claude explícito; compatibilidade do gateway não verificada.')
                command=([exe, *(['--model',model] if args.model else []), *(['--effort',effort] if args.effort else []), *rest] if resume else adapter.command(exe,model,effort,rest))
            else: command=adapter.command(exe,model,effort,rest)
            axurion_opencode = selected == 'opencode' and Path(exe).name.lower().startswith('axurion-opencode')
            if not adapter.configured(home):
                if not sys.stdin.isatty() or input(f'Configurar integração {adapter.display_name} agora? [S/n] ').strip().lower() not in ('', 's', 'sim', 'y', 'yes'):
                    raise CLIError(f'Integração não configurada. Execute axurion install {selected}.')
                models = []
                if selected in ('opencode', 'pi'):
                    catalogue_key = get_key(home,c)
                    models=parse_catalogue(request(c,catalogue_key,'/models')[0])
                if selected == 'opencode': sync_opencode(home,c,models,exe,catalogue_key)
                else: adapter.sync(home,c,models,atomic)
                if not adapter.configured(home): raise CLIError('Integração não pôde ser configurada.')
            if selected == 'opencode' and not adapter.matches_endpoint(home, c['base_url']):
                raise CLIError('URL do OpenCode desatualizada. Execute axurion sync opencode.')
            env=os.environ.copy(); key=get_key(home,c)
            if selected == 'opencode' and Path(exe).name.lower().startswith('axurion-opencode'):
                env['OPENCODE_DISABLE_AUTOUPDATE']='1'
            if selected == 'claude':
                env['ANTHROPIC_BASE_URL']=adapter.base_url(c['base_url']); env['ANTHROPIC_AUTH_TOKEN']=key
                env.pop('ANTHROPIC_API_KEY',None)
            else: env['AXURION_API_KEY']=key

            if selected == 'opencode':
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
                            section = adapter.section(home)
                            model_config = candidate.setdefault(section, {}).setdefault('axurion', {}).setdefault('models', {}).setdefault(model, {})
                            model_config.setdefault('body' if section == 'providers' else 'options', {})['reasoning_effort'] = effort
                            overrides = candidate
                        except (AttributeError, TypeError):
                            print('Aviso: configuração inline de modelo conflitante; preservada.', file=sys.stderr)
                    if axurion_opencode and not no_orchestrator:
                        try:
                            catalogue = parse_catalogue(request(c, key, '/models')[0])
                            if not any(item.id == model for item in catalogue):
                                raise ValueError(f'modelo selecionado {model} não confirmado no catálogo')
                            orchestrator_config(home, env, overrides, resume or any(x == '--agent' or x.startswith('--agent=') for x in rest), opencode_directory(rest), model)
                        except (CLIError, ValueError, OSError, urllib.error.URLError, zipfile.BadZipFile) as e:
                            print(f'Aviso: Orchestrator indisponível ({e}); lançamento legado preservado.', file=sys.stderr)
                    if not resume or args.model or args.effort or overrides != jsonc.loads(env.get('OPENCODE_CONFIG_CONTENT') or '{}'):
                        env['OPENCODE_CONFIG_CONTENT'] = json.dumps(overrides)
            if yolo:
                detail={'opencode':'permissões não negadas explicitamente serão aprovadas automaticamente', 'claude':'verificações de permissão serão ignoradas'}[selected]
                print(f'Aviso: YOLO ativo — {detail}; políticas e restrições externas permanecem aplicáveis.',file=sys.stderr)
            return subprocess.call(command,env=env)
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
