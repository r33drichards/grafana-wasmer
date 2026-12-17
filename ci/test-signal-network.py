"""Remote-only A/B reproduction of signal-induced WASI network starvation."""
import json
import os
import pathlib
import resource
import socketserver
import subprocess
import threading
import time

source = pathlib.Path(__file__).resolve().parent
root = pathlib.Path(os.environ['GRAFANA_PORT_ROOT']).resolve()
evidence = root/'evidence'
module = evidence/'signal-network-probe.wasm'
subprocess.run([str(root/'tools/go/bin/go'), 'build', '-p', '2',
                '-overlay', str(root/'go-overlay.json'), '-o', str(module),
                str(source/'signal-network-probe.go')],
               check=True, timeout=180)


class Echo(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        for _ in range(6):
            data = self.rfile.readline(256)
            if not data:
                return
            # Force the Wasm client to wait for real external socket readiness.
            time.sleep(0.05)
            try:
                self.wfile.write(data)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return


result = {'passed': False, 'cases': []}
try:
    with socketserver.ThreadingTCPServer(('127.0.0.1', 0), Echo) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for mode in ('unguarded-signals', 'wasi-no-signals'):
                before = resource.getrusage(resource.RUSAGE_CHILDREN)
                started = time.monotonic()
                process = subprocess.run([
                    str(root/'tools/wasmer/bin/wasmer'), 'run', '--cranelift',
                    '--compiler-threads', '1', str(module), '--net',
                    '--env', 'GOMEMLIMIT=128MiB', '--', mode,
                    '127.0.0.1:'+str(server.server_address[1])],
                    capture_output=True, text=True, timeout=45)
                (evidence/('signal-network-'+mode+'.log')).write_text(
                    process.stdout+process.stderr)
                # Parse the structured probe outcome, never infer success from exit alone.
                outcome = json.loads(process.stdout.strip().splitlines()[-1])
                after = resource.getrusage(resource.RUSAGE_CHILDREN)
                outcome.update({'exit_code': process.returncode,
                                'host_wall_seconds': time.monotonic()-started,
                                'host_cpu_seconds': after.ru_utime+after.ru_stime-
                                before.ru_utime-before.ru_stime})
                result['cases'].append(outcome)
                if mode == 'unguarded-signals':
                    assert process.returncode == 2 and outcome.get('timeout') is True, outcome
                else:
                    assert process.returncode == 0 and outcome['passed'] is True, outcome
                    assert outcome['completed'] == 24, outcome
            result['passed'] = True
        finally:
            server.shutdown()
            thread.join(timeout=5)
except Exception as error:
    result['error'] = str(error)
    raise
finally:
    (evidence/'signal-network-result.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result))
