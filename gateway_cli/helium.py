"""One Slim ACP session per process, pinned to Gemini Helium High."""
import json
import os
import queue
import subprocess
import sys
import threading
import uuid


MODEL = 'gemini-helium'
EFFORT = 'high'


def error(request, message):
    return {'jsonrpc': '2.0', 'id': request['id'], 'error': {'code': -32000, 'message': message}}


def relay(events, to_agent, to_slim):
    """Delay session/new until both settings are confirmed. Relay permission requests unchanged."""
    opening = pending = ready = None
    options = []
    while True:
        client, msg = events.get()
        if msg is None:
            return
        method = msg.get('method')
        if client:
            if method == 'session/new':
                opening = msg
                ready = None
            elif method in ('session/set_config_option', 'session/set_model'):
                params = msg['params']
                # Slim can reselect the advertised model after session/new.
                if (ready and params.get('sessionId') == ready and
                        params.get('configId') == 'model' and params.get('value') == MODEL):
                    to_slim({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'configOptions': options}})
                else:
                    to_slim(error(msg, 'This executor only supports Gemini Helium High.'))
                continue
            elif method == 'session/prompt' and (not ready or msg['params']['sessionId'] != ready):
                to_slim(error(msg, 'Helium High unavailable. Task not started.'))
                continue
            to_agent(msg)
            continue

        if not method and opening and msg.get('id') == opening['id'] and pending is None:
            if 'error' in msg:
                opening = None
                to_slim(msg)
                continue
            session = msg['result']
            setting, value = 'model', MODEL
        elif not method and pending and msg.get('id') == pending:
            options = msg.get('result', {}).get('configOptions', [])
            confirmed = {o['id']: o.get('currentValue') for o in options}
            if confirmed.get('model') != MODEL or (setting == 'thought_level' and confirmed.get(setting) != EFFORT):
                to_slim(error(opening, 'Antigravity did not confirm Gemini Helium High. Task not started.'))
                return
            if setting == 'thought_level':
                ready = session['sessionId']
                session['configOptions'] = options
                to_slim({'jsonrpc': '2.0', 'id': opening['id'], 'result': session})
                opening = pending = None
                continue
            setting, value = 'thought_level', EFFORT
        else:
            to_slim(msg)
            continue
        pending = uuid.uuid4().hex
        to_agent({'jsonrpc': '2.0', 'id': pending, 'method': 'session/set_config_option',
                  'params': {'sessionId': session['sessionId'], 'configId': setting, 'value': value}})


def run(agy):
    env = os.environ.copy()
    env.pop('AXURION_API_KEY', None)
    env.pop('OPENCODE_CONFIG_CONTENT', None)
    events = queue.Queue(maxsize=128)

    def read(fd, client):
        try:
            with open(fd, 'rb', closefd=False) as stream:
                for line in stream:
                    events.put((client, json.loads(line)))
        except (OSError, ValueError):
            pass
        finally:
            events.put((client, None))

    def send(stream, msg):
        stream.write(json.dumps(msg, ensure_ascii=False).encode('utf-8') + b'\n')
        stream.flush()

    with subprocess.Popen([agy, 'acp'], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for stream, client in ((sys.stdin, True), (proc.stdout, False)):
                threading.Thread(target=read, args=(stream.fileno(), client), daemon=True).start()
            relay(events, lambda msg: send(proc.stdin, msg), lambda msg: send(sys.stdout.buffer, msg))
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    return proc.returncode
