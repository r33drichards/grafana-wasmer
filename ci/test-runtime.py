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

def stop_server():
    jobfile = root/'grafana-test-job.json'
    if not jobfile.exists():
        return
    pid = json.loads(jobfile.read_text())['pid']
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.5)
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass

def healthy():
    deadline = time.monotonic()+600
    while time.monotonic() < deadline:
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
    stop_server()
    run('status-grafana-test.py')
    subprocess.run(['docker', 'rm', '-f', container], capture_output=True)
    subprocess.run(['docker', 'volume', 'rm', container], capture_output=True)
