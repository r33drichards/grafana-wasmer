"""Deploy only a successful, source-matched Wasm proof. Run on hosted CI, not the gateway."""
import gzip
import hashlib
import html
import http.cookiejar
import json
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = 'r33drichards/grafana-wasmer'
MARKER = 'Managed by https://github.com/' + REPO
GRAPHQL = 'https://registry.wasmer.io/graphql'
SOURCE = pathlib.Path(__file__).resolve().parent.parent
ROOT = pathlib.Path(os.environ['GRAFANA_PORT_ROOT']).resolve()
EVIDENCE = ROOT / 'evidence'
PACKAGE = ROOT / 'package'
RESULT = {'passed': False, 'promoted': False}
MASKS = [os.environ.get(name, '') for name in
         ('WASMER_TOKEN', 'GH_TOKEN', 'GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY')]


def safe(value):
    value = str(value)
    for secret in MASKS:
        if secret:
            value = value.replace(secret, '[REDACTED]')
    return value


def run(args, *, timeout=120, cwd=SOURCE):
    result = subprocess.run([str(arg) for arg in args], cwd=cwd, text=True,
                            capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(safe(f'{args[0]} failed ({result.returncode}): '
                                + result.stderr[-3000:] + result.stdout[-1000:]))
    return result.stdout


def github(path):
    return json.loads(run(['gh', 'api', path]))


def graphql(query, variables=None):
    request = urllib.request.Request(
        GRAPHQL, data=json.dumps({'query': query, 'variables': variables or {}}).encode(),
        headers={'Content-Type': 'application/json', 'User-Agent': 'grafana-wasmer-ci',
                 'Authorization': 'Bearer ' + os.environ['WASMER_TOKEN']})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.load(response)
    if result.get('errors'):
        raise RuntimeError(safe(json.dumps(result['errors'])[:3000]))
    return result['data']


def download(url, destination, expected=None):
    with urllib.request.urlopen(url, timeout=60) as source, destination.open('wb') as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)
    if expected and digest(destination) != expected:
        raise RuntimeError('Checksum mismatch: ' + destination.name)


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def proof_inputs(name):
    path = pathlib.PurePosixPath(name)
    return (len(path.parts) == 1 and path.suffix in ('.go', '.py') or
            name == 'reproduction-patches.json' or
            name == 'ci/reproduce.py' or name == 'ci/summarize.py' or
            name.startswith('ci/test-') or name.startswith('ci/wasm-'))


def verified_proof():
    requested = os.environ.get('PROOF_RUN', '').strip()
    if requested and not requested.isdigit():
        raise RuntimeError('proof_run must be a numeric workflow run ID')
    if not requested:
        runs = github(f'repos/{REPO}/actions/workflows/wasmer.yml/runs?branch=main&status=success&per_page=1')
        if not runs['workflow_runs']:
            raise RuntimeError('No successful runtime proof exists')
        requested = str(runs['workflow_runs'][0]['id'])
    proof = github(f'repos/{REPO}/actions/runs/{requested}')
    assert proof['conclusion'] == 'success' and proof['status'] == 'completed'
    assert proof['head_branch'] == 'main'
    assert proof['head_repository']['full_name'] == REPO
    assert proof['path'] == '.github/workflows/wasmer.yml'
    changed = run(['git', 'diff', '--name-only', proof['head_sha'], 'HEAD']).splitlines()
    if any(proof_inputs(path) for path in changed):
        if os.environ['GITHUB_EVENT_NAME'] != 'workflow_dispatch':
            RESULT.update({'deferred': True, 'reason': 'Awaiting a proof matching current runtime sources'})
            return None
        raise RuntimeError('Selected build does not match current runtime source/test inputs')
    RESULT.update({'proof_run': proof['html_url'], 'proof_sha': proof['head_sha'],
                   'deployment_sha': os.environ['GITHUB_SHA']})
    # The tag endpoint excludes unpublished drafts; find the draft by its tag
    # in the authenticated release inventory instead. Never publish it to read it.
    release = None
    for page in range(1, 11):
        releases = github(f'repos/{REPO}/releases?per_page=100&page={page}')
        release = next((item for item in releases if item['tag_name'] == f'build-{requested}'), None)
        if release or len(releases) < 100:
            break
    if release is None:
        raise RuntimeError('Verified build draft release was not visible to the workflow token')
    assert release['draft'], 'Proof artifacts must remain in an unpublished draft'
    names = ['grafana-network.wasm.gz', 'SHA256SUMS', 'build-result.json',
             'grafana-api-create.json', 'grafana-api-read.json']
    for name in names:
        run(['gh', 'release', 'download', f'build-{requested}', '--repo', REPO,
             '--pattern', name, '--dir', EVIDENCE], timeout=300)
        metadata = next(asset for asset in release['assets'] if asset['name'] == name)
        assert metadata['digest'] == 'sha256:' + digest(EVIDENCE / name), name
    expected = dict(line.split()[::-1] for line in (EVIDENCE / 'SHA256SUMS').read_text().splitlines())
    assert digest(EVIDENCE / names[0]) == expected[names[0]]
    checks = ['database_health', 'anonymous_access_rejected', 'login',
              'authenticated_profile', 'dashboard_loaded', 'datasource_loaded', 'datasource_query']
    for phase in ('create', 'read'):
        result = json.loads((EVIDENCE / f'grafana-api-{phase}.json').read_text())
        assert result['passed'] is True and result['phase'] == phase
        assert all(result.get(check) is True for check in checks)
        if phase == 'create':
            assert result.get('wrong_password_rejected') is True
            assert result.get('dashboard_saved') is True
    with gzip.open(EVIDENCE / names[0], 'rb') as source, (PACKAGE / 'grafana.wasm').open('wb') as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)
    built = json.loads((EVIDENCE / 'build-result.json').read_text())
    assert digest(PACKAGE / 'grafana.wasm') == built['wasm_sha256']
    RESULT['wasm_sha256'] = built['wasm_sha256']
    return proof


def stage_package(proof):
    tools = ROOT / 'tools'
    tools.mkdir()
    archive = tools / 'wasmer.tar.gz'
    download('https://github.com/wasmerio/wasmer/releases/download/v7.6.0/wasmer-linux-amd64.tar.gz',
             archive, '82f7efcd2af16a79498d2edde4ea1b6588440c88e7ec82560feea92f6fd5c417')
    with tarfile.open(archive) as source:
        source.extractall(tools, filter='data')
    archive.unlink()
    wasmer = tools / 'bin/wasmer'
    print(run([wasmer, '--version']).strip(), flush=True)
    run(['python3', SOURCE / 'prepare-assets.py'], timeout=300)
    shutil.move(ROOT / 'runtime-home', PACKAGE / 'runtime-home')
    (PACKAGE / 'certificates').mkdir()
    shutil.copy2('/etc/ssl/certs/ca-certificates.crt', PACKAGE / 'certificates/ca-certificates.crt')
    (PACKAGE / 'config').mkdir()
    shutil.copy2(SOURCE / 'deploy/grafana.ini', PACKAGE / 'config/grafana.ini')
    shutil.copy2(SOURCE / 'deploy/wasmer.toml', PACKAGE / 'wasmer.toml')
    # Serve the exact upstream source, modifications, build instructions, and licenses.
    source_dir = PACKAGE / 'runtime-home/public/wasmer-source'
    source_dir.mkdir()
    upstream = json.loads((SOURCE / 'reproduction-patches.json').read_text())['grafana_commit']
    download(f'https://codeload.github.com/grafana/grafana/tar.gz/{upstream}', source_dir / 'grafana-upstream.tar.gz')
    run(['git', 'archive', '--format=tar.gz', '--output', source_dir / 'port-source.tar.gz', proof['head_sha']])
    (source_dir / 'index.html').write_text(
        '<!doctype html><title>Grafana Wasm corresponding source</title>'
        '<h1>Grafana Wasm corresponding source</h1>'
        '<p>This modified Grafana is distributed under AGPL-3.0-only.</p>'
        '<p><a href="grafana-upstream.tar.gz">Exact upstream source</a> '
        '<a href="port-source.tar.gz">Port patches and reproducible build scripts</a></p>'
        '<p>Extract the port archive and follow README.md and ci/reproduce.py. '
        'Compiler checksums, dependencies, and modifications are pinned there.</p>'
        f'<p>Upstream {html.escape(upstream)}; port {html.escape(proof["head_sha"])}</p>')
    run([wasmer, 'package', 'build', '--check', PACKAGE], timeout=600)
    RESULT['package_validated'] = True
    return wasmer


APP_FIELDS = '''id name description url activeVersion { id version }
envVars(first: 100) { edges { node { name sensitive } } }
databases(first: 2) { edges { node { id deletedAt } } }'''


def get_app(owner):
    return graphql('query($owner:String!) { getDeployApp(owner:$owner,name:"grafana") {' + APP_FIELDS + '}}',
                   {'owner': owner})['getDeployApp']


def set_secrets(app, root_url):
    existing = {edge['node']['name']: edge['node'] for edge in app['envVars']['edges']}
    values = [{'name': 'GRAFANA_ROOT_URL', 'value': root_url, 'sensitive': False}]
    for name in ('GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY'):
        if name not in existing:
            values.append({'name': name, 'value': os.environ[name], 'sensitive': True})
        elif not existing[name]['sensitive']:
            raise RuntimeError('Existing Grafana credential is not marked sensitive: ' + name)
    result = graphql('''mutation($input:UpdateEnvVarsInput!) {
        updateEnvVars(input:$input) { success envVars { name sensitive } }
    }''', {'input': {'appId': app['id'], 'envVars': values}})['updateEnvVars']
    assert result['success'] is True


def write_config(owner, bootstrap=False, nonce=None):
    config = {'kind': 'wasmer.io/App.v0', 'name': 'grafana', 'owner': owner,
              'description': MARKER, 'package': '.', 'debug': False,
              'env': {'PORT': '8080'},
              'capabilities': {'database': {'engine': 'mysql'}},
              'locality': {'regions': ['fr-roub1']}}
    if bootstrap:
        # Establish app identity/database without ever creating the default admin.
        # The real credentials are saved as sensitive app variables before login is enabled.
        config['env'].update({'GF_SECURITY_DISABLE_INITIAL_ADMIN_CREATION': 'true',
                              'GF_AUTH_DISABLE_LOGIN_FORM': 'true', 'GF_AUTH_BASIC_ENABLED': 'false'})
    if nonce is not None:
        config['env']['GRAFANA_DEPLOY_PROOF'] = nonce
    # Pinned 7.6.0 uses a serde YAML enum, which requires !http rather than
    # the map form in the current docs. JSON flow values are valid YAML for
    # the remaining fields. Never parse CLI-rewritten YAML as JSON afterward.
    encoded = ''.join(key + ': ' + json.dumps(value) + '\n' for key, value in config.items())
    encoded += ('health_checks:\n  - !http\n    method: get\n    path: /api/health\n'
                '    interval: 30s\n    timeout: 10s\n    unhealthy_threshold: 3\n'
                '    healthy_threshold: 1\n    expected_status_codes: [200]\n')
    (PACKAGE / 'app.yaml').write_text(encoded)


def deploy_preview(wasmer, owner, bootstrap=False, nonce=None):
    write_config(owner, bootstrap, nonce)
    output = run([wasmer, 'deploy', '--dir', PACKAGE, '--non-interactive',
                  '--publish-package', '--no-wait', '--no-default', '--format', 'json'], timeout=900)
    # CLI JSON is captured, never printed (future CLI output could contain config).
    version = json.loads(output)
    return version


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(req.full_url).netloc != urllib.parse.urlparse(newurl).netloc:
            raise RuntimeError('Refusing cross-host authentication redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url):
    parsed = urllib.parse.urlparse(url)
    assert parsed.scheme == 'https' and parsed.hostname.endswith('.wasmer.app')
    assert parsed.port in (None, 443) and not parsed.username and not parsed.password
    return url.rstrip('/')


def api_checks(url, *, create=False):
    base = check_url(url)
    opener = urllib.request.build_opener(SameHostRedirect(),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, body=None, expected=200):
        req = urllib.request.Request(base + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', 'Origin': base})
        try:
            with opener.open(req, timeout=45) as response:
                status, payload = response.status, response.read(2 * 1024 * 1024)
        except urllib.error.HTTPError as error:
            status, payload = error.code, error.read(2048)
        if status != expected:
            raise RuntimeError(f'{path}: expected HTTP {expected}, got {status}')
        return json.loads(payload) if payload else None

    deadline = time.monotonic() + 600
    last_error = 'not yet attempted'
    while time.monotonic() < deadline:
        try:
            health = request('/api/health')
            assert health['database'] == 'ok'
            break
        except (OSError, ValueError, RuntimeError, AssertionError) as error:
            last_error = safe(error)
            time.sleep(10)
    else:
        raise RuntimeError('Managed-MySQL HTTP readiness failed: ' + last_error)
    checks = {'database_health': True}
    request('/api/user', expected=401)
    checks['anonymous_access_rejected'] = True
    request('/login', {'user': 'grafana-admin', 'password': 'intentionally-invalid'}, expected=401)
    checks['wrong_password_rejected'] = True
    request('/login', {'user': 'grafana-admin', 'password': os.environ['GRAFANA_ADMIN_PASSWORD']})
    assert request('/api/user')['login'] == 'grafana-admin'
    checks['authenticated_login'] = True
    # Dedicated smoke records only; never overwrite a user's datasource/dashboard.
    uid = 'wasmer-ci-' + os.environ['GITHUB_RUN_ID']
    if create:
        request('/api/datasources', {'uid': uid, 'name': uid, 'type': 'grafana-testdata-datasource',
                                    'access': 'proxy', 'isDefault': False})
        saved = request('/api/dashboards/db', {'dashboard': {'uid': uid, 'title': uid,
            'schemaVersion': 41, 'version': 0, 'panels': []}, 'overwrite': False})
        assert saved['status'] == 'success'
    assert request('/api/dashboards/uid/' + uid)['dashboard']['title'] == uid
    assert request('/api/datasources/uid/' + uid)['type'] == 'grafana-testdata-datasource'
    checks['dashboard_and_datasource_persistence'] = True
    query = request('/api/ds/query', {'from': 'now-5m', 'to': 'now', 'queries': [{
        'refId': 'A', 'datasource': {'uid': uid, 'type': 'grafana-testdata-datasource'},
        'scenarioId': 'random_walk', 'intervalMs': 1000, 'maxDataPoints': 20}]})
    assert query['results']['A']['frames'][0]['data']['values']
    checks['datasource_query'] = True
    # Serve the real matching frontend and source offer, not merely a healthy API.
    for path, marker in [('/login', b'<html'), ('/public/wasmer-source/index.html', b'corresponding source')]:
        with opener.open(base + path, timeout=45) as response:
            assert response.status == 200 and marker in response.read(2 * 1024 * 1024).lower()
    checks['frontend_and_source_offer'] = True
    return checks


def main():
    for name in ('WASMER_TOKEN', 'GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY'):
        if len(os.environ.get(name, '')) < 24:
            raise RuntimeError('Missing or insufficient repository secret: ' + name)
    viewer = graphql('{ viewer { username } }')['viewer']
    if not viewer:
        raise RuntimeError('Wasmer token did not authenticate')
    owner = viewer['username']
    assert re.fullmatch(r'[A-Za-z0-9_-]+', owner)
    RESULT['wasmer_authenticated'] = True
    app = get_app(owner)
    if app and app['description'] != MARKER:
        raise RuntimeError('An existing grafana app is not managed by this repository; left unchanged')
    proof = verified_proof()
    if not proof:
        return
    print('Verified successful runtime evidence and matching source; staging package.', flush=True)
    wasmer = stage_package(proof)
    if not app:
        print('Provisioning app identity and managed MySQL with login disabled.', flush=True)
        deploy_preview(wasmer, owner, bootstrap=True)
        app = get_app(owner)
        assert app is not None
    RESULT['app_id'] = app['id']
    RESULT['url'] = check_url(app['url'])
    RESULT['previous_active_version'] = (app.get('activeVersion') or {}).get('id')
    set_secrets(app, RESULT['url'])
    print('Deploying preview with sensitive app credentials.', flush=True)
    candidate = deploy_preview(wasmer, owner)
    RESULT['candidate_id'] = candidate['id']
    RESULT['preview_checks'] = api_checks(candidate['url'], create=True)
    # A second version verifies managed storage without re-creating smoke records.
    # Include a non-secret nonce so the platform creates a distinct deployment.
    persisted = deploy_preview(wasmer, owner, nonce=os.environ['GITHUB_RUN_ID'])
    RESULT['persistence_checks'] = api_checks(persisted['url'])
    RESULT['candidate_id'] = persisted['id']
    current = get_app(owner)
    assert any(not edge['node']['deletedAt'] for edge in current['databases']['edges'])
    RESULT['managed_database_verified'] = True
    promoted = graphql('''mutation($input:MarkAppVersionAsActiveInput!) {
      markAppVersionAsActive(input:$input) { app { id url activeVersion { id } } }
    }''', {'input': {'appVersion': persisted['id']}})['markAppVersionAsActive']['app']
    assert promoted['activeVersion']['id'] == persisted['id']
    RESULT['promoted'] = True
    try:
        RESULT['live_checks'] = api_checks(promoted['url'])
    except Exception:
        previous = RESULT['previous_active_version']
        if previous:
            graphql('''mutation($input:MarkAppVersionAsActiveInput!) {
              markAppVersionAsActive(input:$input) { app { activeVersion { id } } }
            }''', {'input': {'appVersion': previous}})
            RESULT.update({'promoted': False, 'rolled_back': True})
        raise
    RESULT.update({'passed': True, 'url': promoted['url']})


if __name__ == '__main__':
    ROOT.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(exist_ok=True)
    PACKAGE.mkdir(exist_ok=True)
    try:
        main()
    except Exception as error:
        RESULT['error'] = safe(error)
        print('Deployment stopped: ' + safe(error), flush=True)
        raise SystemExit(1)
    finally:
        (EVIDENCE / 'deployment-result.json').write_text(json.dumps(RESULT, indent=2) + '\n')
        print(json.dumps(RESULT, indent=2), flush=True)
