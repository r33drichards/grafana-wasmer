import json
import os
import pathlib
import shutil
import signal
import subprocess
import time
import urllib.error
import urllib.request

source = pathlib.Path(__file__).resolve().parent.parent
root = pathlib.Path(os.environ['GRAFANA_PORT_ROOT']).resolve()
environment = os.environ | {'GRAFANA_WASM_MODULE': str(root/'evidence/grafana-network.wasmu')}
container = 'grafana-wasm-mysql-20261217'

def run(script, *args):
    return subprocess.run(['python3', str(source/script), *args], cwd=root, env=environment, check=True)

def process_snapshot(label):
    jobfile = root/'grafana-test-job.json'
    if not jobfile.exists():
        return []
    group = json.loads(jobfile.read_text())['pid']
    output = subprocess.run(
        ['ps', '-eo', 'pid=,ppid=,pgid=,stat=,etimes=,pcpu=,rss=,comm='],
        check=True, capture_output=True, text=True, timeout=5).stdout
    members = []
    for line in output.splitlines():
        fields = line.split(None, 7)
        if len(fields) == 8 and int(fields[2]) == group:
            members.append(dict(zip(('pid', 'ppid', 'pgid', 'state', 'elapsed_seconds',
                                     'cpu_percent', 'rss_kib', 'command'), fields)))
    with (root/'evidence/grafana-process-samples.jsonl').open('a') as file:
        file.write(json.dumps({'label': label, 'time': time.time(), 'group': group,
                               'members': members})+'\n')
    return [member for member in members if not member['state'].startswith('Z')]

def stop_server():
    jobfile = root/'grafana-test-job.json'
    if not jobfile.exists():
        return
    pid = json.loads(jobfile.read_text())['pid']
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        jobfile.unlink(missing_ok=True)
        return
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        if not process_snapshot('stopping'):
            jobfile.unlink(missing_ok=True)
            return
        time.sleep(0.5)
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    time.sleep(1)
    if process_snapshot('after-kill'):
        raise RuntimeError('Wasm process group survived cleanup')
    jobfile.unlink(missing_ok=True)

def healthy():
    deadline = time.monotonic()+600
    next_snapshot = time.monotonic()
    while time.monotonic() < deadline:
        if time.monotonic() >= next_snapshot:
            process_snapshot('readiness')
            next_snapshot = time.monotonic()+30
        try:
            with urllib.request.urlopen('http://127.0.0.1:13000/api/health', timeout=3) as response:
                if response.status == 200 and json.load(response)['database'] == 'ok':
                    return
        except (OSError, ValueError, KeyError):
            pass
        exit_file = root/'evidence/grafana-runtime-exit.json'
        if exit_file.exists():
            raise RuntimeError('Wasm runtime exited before becoming healthy: '+exit_file.read_text())
        time.sleep(5)
    raise RuntimeError('Full Grafana readiness timed out')

try:
    run('prepare-mysql.py')
    config = root/'test-config'
    config.mkdir(mode=0o700)
    shutil.copy2(root/'mysql-ca.pem', config/'mysql-ca.pem')
    auth = dict(line.split('=', 1) for line in (root/'mysql-test.env').read_text().splitlines())
    with os.fdopen(os.open(config/'auth.json', os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600), 'w') as f:
        json.dump(auth, f)
    shutil.copy2(source/'grafana-test.ini', root/'grafana-test.ini')
    run('prepare-assets.py')
    run('start-grafana-test.py', 'cranelift')
    healthy()
    run('grafana-api-test.py', 'create')
    stop_server()
    time.sleep(2)
    (root/'evidence/grafana-runtime-exit.json').unlink(missing_ok=True)
    run('start-grafana-test.py', 'cranelift')
    healthy()
    run('grafana-api-test.py', 'read')
finally:
    try:
        process_snapshot('before-cleanup')
    finally:
        try:
            stop_server()
        finally:
            try:
                run('status-grafana-test.py')
            finally:
                subprocess.run(['docker', 'rm', '-f', container], capture_output=True, timeout=30)
                subprocess.run(['docker', 'volume', 'rm', container], capture_output=True, timeout=30)
