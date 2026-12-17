"""Emit only allowlisted evidence and secret-redacted test diagnostics."""
import os
import pathlib

root = pathlib.Path(os.environ['GRAFANA_PORT_ROOT'])
secrets = []
envfile = root/'mysql-test.env'
if envfile.exists():
    secrets.extend(line.split('=', 1)[1] for line in envfile.read_text().splitlines() if 'PASSWORD=' in line)
for name in ('admin-password', 'mysql-password', 'secret-key'):
    file = root/'test-config'/name
    if file.exists():
        secrets.append(file.read_text())

def redact(text):
    for secret in secrets:
        if secret:
            text = text.replace(secret, '[REDACTED]')
    return text

for name in ('build-result.json', 'build.log', 'aot.log', 'grafana-api-create.json',
             'grafana-api-read.json', 'grafana-runtime-exit.json', 'grafana-runtime.log'):
    file = root/'evidence'/name
    if file.exists():
        print(name)
        print(redact(file.read_text(errors='replace')[-14000:]))
