"""Bounded Binaryen size feasibility check; altered Wasm must repeat runtime proof."""
import json
import os
import pathlib
import resource
import subprocess
import tarfile
import time

import deploy

root, evidence = deploy.ROOT, deploy.EVIDENCE
result = {'passed': False, 'package_limit_bytes': 536870912}


def uleb(file):
    value = shift = 0
    while True:
        byte = file.read(1)
        if not byte:
            raise ValueError('Truncated Wasm section')
        value |= (byte[0] & 127) << shift
        if not byte[0] & 128:
            return value
        shift += 7
        if shift > 35:
            raise ValueError('Invalid Wasm section length')


def sections(path):
    found = []
    with path.open('rb') as file:
        assert file.read(8) == b'\0asm\x01\0\0\0'
        while section := file.read(1):
            length = uleb(file)
            found.append({'id': section[0], 'bytes': length})
            file.seek(length, 1)
    return found


def optimizer_limits():
    # Remote subprocess only; leave the host, gateway and provider limits unchanged.
    resource.setrlimit(resource.RLIMIT_AS, (12 * 1024**3, 12 * 1024**3))


try:
    root.mkdir(parents=True)
    evidence.mkdir()
    deploy.PACKAGE.mkdir()
    proof = deploy.verified_proof()
    assert proof is not None
    original = deploy.PACKAGE / 'grafana.wasm'
    result.update({'parent_proof_run': proof['id'], 'parent_proof_sha': proof['head_sha'],
                   'before_bytes': original.stat().st_size, 'sections': sections(original)})
    print(json.dumps(result), flush=True)
    tools = root / 'tools'
    tools.mkdir()
    archive = tools / 'binaryen.tar.gz'
    deploy.download('https://github.com/WebAssembly/binaryen/releases/download/version_134.a/'
                    'binaryen-version_134.a-x86_64-linux.tar.gz', archive,
                    '1d36402f83ccef82f7d53ed5cc4a1f55b73b4e9e141e469397cdcdc33d46f6dd')
    with tarfile.open(archive) as tar:
        tar.extractall(tools, filter='data')
    archive.unlink()
    optimizer = next(tools.glob('binaryen-*/bin/wasm-opt'))
    print(deploy.run([optimizer, '--version']), flush=True)
    optimized = evidence / 'grafana-network.wasm'
    args = [str(optimizer), str(original), '-Oz', '--enable-bulk-memory',
            '--enable-sign-ext', '--enable-nontrapping-float-to-int',
            '--enable-multivalue', '--strip-debug', '--strip-producers', '-o', str(optimized)]
    result['optimizer'] = {'version': '134.a', 'seconds_limit': 900,
                           'address_space_limit_bytes': 12 * 1024**3, 'cores': 1,
                           'flags': args[2:-2]}
    started = time.monotonic()
    with (evidence / 'optimization.log').open('w') as log:
        attempt = subprocess.run(args, stdout=log, stderr=subprocess.STDOUT,
            timeout=900, preexec_fn=optimizer_limits)
    result.update({'optimization_exit': attempt.returncode,
                   'optimization_seconds': round(time.monotonic() - started, 2)})
    if attempt.returncode:
        raise RuntimeError('Bounded optimizer failed; see optimization.log')
    result['after_bytes'] = optimized.stat().st_size
    result['optimized_sha256'] = deploy.digest(optimized)
    if optimized.stat().st_size >= result['package_limit_bytes']:
        raise RuntimeError('Optimized module alone still exceeds the registry package limit')
    archive = tools / 'wasmer.tar.gz'
    destination = tools / 'wasmer'
    destination.mkdir()
    deploy.download('https://github.com/wasmerio/wasmer/releases/download/v7.6.0/wasmer-linux-amd64.tar.gz',
                    archive, '82f7efcd2af16a79498d2edde4ea1b6588440c88e7ec82560feea92f6fd5c417')
    with tarfile.open(archive) as tar:
        tar.extractall(destination, filter='data')
    archive.unlink()
    with (evidence / 'aot.log').open('w') as log:
        subprocess.run([str(destination / 'bin/wasmer'), 'compile', '--cranelift',
            '--compiler-threads', '1', str(optimized), '-o', str(evidence / 'grafana-network.wasmu')],
            stdout=log, stderr=subprocess.STDOUT, timeout=900, check=True)
    deploy.run(['python3', deploy.SOURCE / 'ci/test-runtime.py'], timeout=1500)
    result['runtime_reverified'] = True
    built = json.loads((evidence / 'build-result.json').read_text())
    built.update({'wasm_sha256': result['optimized_sha256'], 'parent_proof_run': proof['id'],
                  'optimization': result['optimizer']})
    (evidence / 'build-result.json').write_text(json.dumps(built) + '\n')
    deploy.run(['gzip', '-1', '-k', optimized], timeout=120)
    (evidence / 'SHA256SUMS').write_text(deploy.digest(evidence / 'grafana-network.wasm.gz') +
                                      '  grafana-network.wasm.gz\n')
    result['passed'] = True
    (evidence / 'size-result.json').write_text(json.dumps(result, indent=2) + '\n')
    deploy.run(['gh', 'release', 'create', 'build-' + os.environ['GITHUB_RUN_ID'],
        '--repo', deploy.REPO, '--draft', '--title', 'Size-optimized Grafana runtime proof',
        '--notes', 'Binaryen optimization with repeated actual-Wasm MySQL/API/restart proof. No deployment implied.',
        *[evidence / name for name in ('grafana-network.wasm.gz', 'SHA256SUMS', 'build-result.json',
            'grafana-api-create.json', 'grafana-api-read.json', 'size-result.json')]], timeout=300)
except Exception as error:
    result.update({'passed': False, 'error': deploy.safe(error)})
    print(deploy.safe(error), flush=True)
    raise SystemExit(1)
finally:
    if evidence.exists():
        (evidence / 'size-result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
