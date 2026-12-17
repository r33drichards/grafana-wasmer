"""Remote-only listener restart/exclusivity regression using real Wasm sockets."""
import json
import os
import pathlib
import socket
import subprocess
import time

source = pathlib.Path(__file__).resolve().parent
root = pathlib.Path(os.environ['GRAFANA_PORT_ROOT']).resolve()
evidence = root/'evidence'
module = evidence/'listener-restart-probe.wasm'
result = {'passed': False, 'attempts': []}


def command(mode, address, token):
    return [str(root/'tools/wasmer/bin/wasmer'), 'run', '--cranelift',
            '--compiler-threads', '1', str(module), '--net',
            '--env', 'GOMEMLIMIT=128MiB', '--', mode, address, token]


def records(log):
    values = []
    for line in log.read_text().splitlines():
        try:
            values.append(json.loads(line))
        except ValueError:
            pass
    return values


try:
    subprocess.run([str(root/'tools/go/bin/go'), 'build', '-p', '2',
                    '-overlay', str(root/'go-overlay.json'), '-o', str(module),
                    str(source/'listener-restart-probe.go')], check=True, timeout=180)
    address = '127.0.0.1:0'
    for attempt in range(3):
        token = 'wasm-listener-round-'+str(attempt)
        log = evidence/('listener-restart-'+str(attempt)+'.log')
        started = time.monotonic()
        with log.open('w') as output:
            process = subprocess.Popen(command('serve', address, token),
                                       stdout=output, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic()+15
                while True:
                    ready = next((r for r in records(log) if r.get('ready')), None)
                    if ready:
                        break
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError('Listener failed readiness: '+log.read_text()[-3000:])
                    time.sleep(0.05)
                if attempt == 0:
                    address = ready['address']
                    # SO_REUSEADDR must NOT permit two simultaneous listeners.
                    contender = subprocess.run(command('bind-only', address, token),
                                               capture_output=True, text=True, timeout=15)
                    (evidence/'listener-restart-exclusive.log').write_text(
                        contender.stdout+contender.stderr)
                    outcome = json.loads(contender.stdout.strip().splitlines()[-1])
                    assert contender.returncode == 2 and outcome.get('address_in_use') is True, outcome
                    result['live_listener_exclusive'] = True
                assert ready['address'] == address, ready
                host, port = address.rsplit(':', 1)
                payload = (token+'\n').encode()
                with socket.create_connection((host, int(port)), timeout=5) as client:
                    client.sendall(payload)
                    received = b''
                    while True:
                        data = client.recv(256)
                        if not data:
                            break
                        received += data
                        assert len(received) <= len(payload), received
                    assert received == payload, received
                assert process.wait(timeout=5) == 0, log.read_text()[-3000:]
                assert records(log)[-1]['passed'] is True, records(log)
                # Prove that the repeated bind really faces TIME_WAIT, rather
                # than relying on an arbitrary delay or changing the port.
                sockets = subprocess.run(['ss', '-H', '-tan', 'state', 'time-wait',
                                          'sport', '=', ':'+port],
                                         capture_output=True, text=True, check=True, timeout=5)
                assert sockets.stdout.strip(), 'No server-side TIME_WAIT observed'
                result['attempts'].append({'address': address, 'passed': True,
                                           'server_time_wait': True,
                                           'host_wall_seconds': time.monotonic()-started})
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
    result['passed'] = True
except Exception as error:
    result['error'] = str(error)
    raise
finally:
    (evidence/'listener-restart-result.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result))
