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

for name in ('signal-network-result.json', 'signal-network-unguarded-signals.log',
             'signal-network-wasi-no-signals.log',
             'listener-restart-result.json', 'listener-restart-exclusive.log',
             'listener-restart-0.log', 'listener-restart-1.log', 'listener-restart-2.log',
             'build-result.json', 'build.log', 'aot.log', 'grafana-api-create.json',
             'grafana-api-read.json', 'grafana-runtime-exit.json', 'grafana-runtime.log',
             'grafana-process-samples.jsonl'):
    file = root/'evidence'/name
    if file.exists():
        print(name)
        print(redact(file.read_text(errors='replace')[-14000:]))

# Restart rotates the first runtime log. Keep its bounded, redacted tail too.
for file in sorted((root/'evidence').glob('grafana-runtime-[0-9]*.log'))[-2:]:
    print(file.name)
    print(redact(file.read_text(errors='replace')[-14000:]))

for file in sorted((root/'test-tmp').glob('grafana-startup-*.txt'))[:3]:
    text = redact(file.read_text(errors='replace'))
    blocks = text.split('\n\n')
    priority = [block for block in blocks if 'WASM_STARTUP_SAMPLE' in block or
                '/services/apiserver/' in block or '/pkg/server/' in block]
    remainder = [block for block in blocks if block not in priority]
    excerpt = '\n\n'.join(priority+remainder)
    print(file.name, 'prioritized startup stacks; output capped at 128 KiB')
    print(excerpt[:131072])
    if len(excerpt) > 131072:
        print('DIAGNOSTIC_OUTPUT_TRUNCATED')
