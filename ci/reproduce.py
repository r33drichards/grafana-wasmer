"""Reproduce the existing port, not its historical failed build attempts."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
import urllib.request

source = pathlib.Path(__file__).resolve().parent.parent
root = pathlib.Path(os.environ['GRAFANA_PORT_ROOT']).resolve()
root.mkdir(parents=True, exist_ok=True)
evidence = root/'evidence'
evidence.mkdir(exist_ok=True)
tools = root/'tools'
tools.mkdir(exist_ok=True)
environment = os.environ | {
    'PATH': str(tools/'go/bin')+':'+str(tools/'wasmer/bin')+':'+os.environ['PATH'],
    'GOMAXPROCS': '4', 'GOMEMLIMIT': '5GiB', 'GRAFANA_PORT_ROOT': str(root),
}

def run(args, cwd=root, **kwargs):
    return subprocess.run(args, cwd=cwd, env=environment, check=True, **kwargs)

assets = [
    ('go.tar.gz', 'https://go.dev/dl/go1.27.4.linux-amd64.tar.gz',
     '7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840', tools),
    ('wasmer.tar.gz', 'https://github.com/wasmerio/wasmer/releases/download/v7.6.0/wasmer-linux-amd64.tar.gz',
     '82f7efcd2af16a79498d2edde4ea1b6588440c88e7ec82560feea92f6fd5c417', tools/'wasmer'),
]
for name, url, expected, destination in assets:
    archive = root/name
    urllib.request.urlretrieve(url, archive)
    with archive.open('rb') as file:
        assert hashlib.file_digest(file, 'sha256').hexdigest() == expected, name
    destination.mkdir(exist_ok=True)
    with tarfile.open(archive) as tar:
        tar.extractall(destination, filter='data')
    archive.unlink()

changes = json.loads((source/'reproduction-patches.json').read_text())
grafana = root/'grafana'
if grafana.exists():
    raise RuntimeError('Existing checkout must be inspected, not overwritten')
run(['git', 'clone', '--depth=1', '--branch=v13.4.0', 'https://github.com/grafana/grafana.git', str(grafana)])
commit = run(['git', 'rev-parse', 'HEAD'], cwd=grafana, capture_output=True, text=True).stdout.strip()
assert commit == changes['grafana_commit']
run(['patch', '-p1', '--batch'], cwd=grafana, input=changes['grafana_patch'], text=True)
run(['patch', '-p1', '--batch', '--fuzz=0'], cwd=grafana,
    input=changes['grafana_signal_patch'], text=True)

# Pin each diagnostic insertion to the inspected upstream source. A drifted
# marker must fail the build instead of silently omitting startup evidence.
startup_markers = {
    'pkg/services/apiserver/builder/helper.go': [
        ('for group, buildersForGroup := range buildersGroupMap {',
         '\n\t\tklog.InfoS("WASM_STARTUP builder begin", "group", group)'),
        ('if err := server.InstallAPIGroup(&g); err != nil {',
         None),
    ],
    'pkg/services/apiserver/appinstaller/installer.go': [
        ('logger.Debug("Installing APIs for app installer", "app", installer.ManifestData().AppName)',
         '\n\t\tlogger.Info("WASM_STARTUP app begin", "app", installer.ManifestData().AppName)'),
    ],
    'pkg/services/apiserver/service.go': [
        ('// Install the API group+version for existing builders',
         '\n\ts.log.Info("WASM_STARTUP builder installation")'),
        ('if err := appinstaller.InstallAPIs(', None),
        ('prepared := server.PrepareRun()',
         '\n\ts.log.Info("WASM_STARTUP core server prepared")'),
    ],
}
for relative, markers in startup_markers.items():
    file = grafana/relative
    text = file.read_text()
    for marker, suffix in markers:
        assert text.count(marker) == 1, (relative, marker)
        if suffix is not None:
            text = text.replace(marker, marker+suffix, 1)
        elif marker.startswith('if err := server.InstallAPIGroup'):
            text = text.replace(marker, 'klog.InfoS("WASM_STARTUP builder storage ready", "group", group)\n\t\t'+marker, 1)
        else:
            text = text.replace(marker, 's.log.Info("WASM_STARTUP app installation")\n\t'+marker, 1)
    file.write_text(text)
shutil.copy2(source/'ci/wasm-startup-diagnostics.go', grafana/'pkg/cmd/grafana/wasm_startup_diagnostics.go')
run(['gofmt', '-w', *[str(grafana/name) for name in startup_markers],
     str(grafana/'pkg/cmd/grafana/wasm_startup_diagnostics.go')])

for module in changes['modules']:
    data = run(['go', 'mod', 'download', '-json', module['name']+'@'+module['version']],
               capture_output=True, text=True)
    original = pathlib.Path(json.loads(data.stdout)['Dir'])
    port = root/'ports'/module['directory']
    shutil.copytree(original, port)
    for file in [port, *port.rglob('*')]:
        if not file.is_symlink():
            file.chmod(file.stat().st_mode | 0o200)
    run(['patch', '-p1', '--batch'], cwd=port, input=module['patch'], text=True)
    run(['go', 'work', 'edit', '-replace='+module['name']+'='+str(port)], cwd=grafana)
run(['go', 'work', 'edit', '-replace=github.com/Yiling-J/theine-go=github.com/Yiling-J/theine-go@'+changes['theine_version']], cwd=grafana)
shutil.copy2(source/'wasix_socket_wasip1.go', root/'wasix_socket_wasip1.go')
run(['python3', str(source/'11-network-overlay.py')])
environment.update({'GOOS': 'wasip1', 'GOARCH': 'wasm', 'CGO_ENABLED': '0'})
# Confirm the diagnosed signal busy loop against delayed external TCP replies
# before spending time on the full backend rebuild. Both cases run as Wasm.
run(['python3', str(source/'ci/test-signal-network.py')], timeout=300)
# Require real separate-process listener restarts across server-side TIME_WAIT,
# with exclusive live binding, before rebuilding the full backend.
run(['python3', str(source/'ci/test-listener-restart.py')], timeout=300)
with (evidence/'build.log').open('w') as log:
    run(['go', 'build', '-p', '4', '-tags=oss,grafana_mysql_only,grafana_wasm_diagnostics',
         '-overlay', str(root/'go-overlay.json'),
         '-ldflags=-s -w -X main.version=13.4.0-wasmer-port -X main.commit='+commit+' -X main.buildBranch=wasmer-port',
         '-o', str(evidence/'grafana-network.wasm'), './pkg/cmd/grafana'],
        cwd=grafana, stdout=log, stderr=subprocess.STDOUT, timeout=1500)
with (evidence/'grafana-network.wasm').open('rb') as file:
    digest = hashlib.file_digest(file, 'sha256').hexdigest()
(evidence/'build-result.json').write_text(json.dumps({'commit': commit, 'wasm_sha256': digest})+'\n')
print('Full Grafana Wasm backend built; runtime verification remains separate')
