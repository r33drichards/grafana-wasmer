"""Read-only zero-packing feasibility bounds; never produces deployable bytes."""
import heapq
import json
import mmap
import os
import pathlib
import re
import resource
import subprocess
import sys
import tempfile
import time

import deploy

LIMIT = 536870912
THRESHOLDS = (8, 16, 32, 64, 128, 256, 1024, 4096)
ZERO_RUNS = re.compile(b'\x00{8,}')


def leb(data, position, end, signed=False):
    value = shift = 0
    for _ in range(5):
        if position >= end:
            raise ValueError('Truncated LEB')
        byte = data[position]
        position += 1
        value |= (byte & 127) << shift
        shift += 7
        if not byte & 128:
            if signed and byte & 64:
                value -= 1 << shift
            if not -(2**31) <= value < 2**32:
                raise ValueError('Out-of-range 32-bit LEB')
            return value, position
    raise ValueError('Invalid LEB length')


def analyze(path):
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    report = {'read_only': True, 'analysis_passed': False,
              'runtime_reverified': False, 'package_limit_bytes': LIMIT,
              'before_bytes': path.stat().st_size, 'sections': [],
              'zero_runs': {str(n): {'count': 0, 'bytes': 0} for n in THRESHOLDS}}
    zero_bytes = payload_bytes = segment_count = 0
    largest_runs = []
    ranges = []
    ordered = True
    previous_end = 0
    started = time.monotonic()
    with path.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:8] != b'\0asm\x01\0\0\0':
            raise ValueError('Invalid core Wasm header')
        position = 8
        while position < len(data):
            section_id = data[position]
            length, start = leb(data, position + 1, len(data))
            end = start + length
            if end > len(data):
                raise ValueError('Section extends beyond module')
            report['sections'].append({'id': section_id, 'bytes': length})
            if section_id == 11:
                if segment_count:
                    raise ValueError('Duplicate data section')
                segment_count, cursor = leb(data, start, end)
                for _ in range(segment_count):
                    mode, cursor = leb(data, cursor, end)
                    if mode != 0 or data[cursor:cursor + 1] != b'\x41':
                        raise ValueError('Expected active memory-zero i32.const data segment')
                    offset, cursor = leb(data, cursor + 1, end, signed=True)
                    if data[cursor:cursor + 1] != b'\x0b':
                        raise ValueError('Unsupported offset expression')
                    offset &= 0xffffffff
                    size, cursor = leb(data, cursor + 1, end)
                    stop = cursor + size
                    if stop > end:
                        raise ValueError('Data extends beyond section')
                    if offset + size > 2**32:
                        raise ValueError('Data extends beyond 32-bit memory')
                    ordered = ordered and offset >= previous_end
                    ranges.append((offset, offset + size))
                    payload_bytes += size
                    for chunk in range(cursor, stop, 1024**2):
                        zero_bytes += data[chunk:min(chunk + 1024**2, stop)].count(b'\0')
                    for match in ZERO_RUNS.finditer(data, cursor, stop):
                        # No matches or binary content are emitted, only aggregate lengths.
                        count = match.end() - match.start()
                        for threshold in THRESHOLDS:
                            if count >= threshold:
                                report['zero_runs'][str(threshold)]['count'] += 1
                                report['zero_runs'][str(threshold)]['bytes'] += count
                        if len(largest_runs) < 100000:
                            heapq.heappush(largest_runs, count)
                        elif count > largest_runs[0]:
                            heapq.heapreplace(largest_runs, count)
                    previous_end = offset + size
                    cursor = stop
                if cursor != end:
                    raise ValueError('Trailing data section bytes')
            position = end
    if not segment_count:
        raise ValueError('No data segments found')
    highest_end = overlap_count = 0
    for start, end in sorted(ranges):
        if start < highest_end and start != end:
            overlap_count += 1
        highest_end = max(highest_end, end)
    # These intentionally optimistic bounds ignore all replacement headers and
    # frontend/package bytes. They can rule packing OUT, never prove it safe or fit.
    report.update({'analysis_passed': True, 'data_segments': segment_count,
                   'data_segments_in_address_order': ordered,
                   'overlapping_data_segments': overlap_count,
                   'linker_segment_cap_reached': segment_count == 100000,
                   'data_payload_bytes': payload_bytes, 'data_zero_bytes': zero_bytes,
                   'optimistic_module_bytes_if_every_data_zero_removed': path.stat().st_size - zero_bytes,
                   'optimistic_module_bytes_if_all_runs_ge_8_removed':
                       path.stat().st_size - report['zero_runs']['8']['bytes'],
                   'largest_100000_zero_runs_bytes': sum(largest_runs),
                   'analysis_seconds': round(time.monotonic() - started, 2),
                   'peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                   'limits': {'cores': 1, 'address_space_bytes': 2 * 1024**3,
                              'cpu_seconds': 120, 'wall_seconds': 180},
                   'note': 'Optimistic bounds only; no module transformation, runtime test, or deployment.'})
    return report


def self_test():
    # Valid Wasm data need not be in address order. Exercise that case and
    # verify counting is confined to payload bytes, not binary section headers.
    payload = (b'\x02\x00\x41\x20\x0b\x09A' + b'\0' * 8 +
               b'\x00\x41\x00\x0b\x12B' + b'\0' * 16 + b'C')
    module = b'\0asm\x01\0\0\0\x05\x03\x01\x00\x01\x0b' + bytes([len(payload)]) + payload
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / 'fixture.wasm'
        path.write_bytes(module)
        result = analyze(path)
        assert result['analysis_passed'] and result['data_segments'] == 2
        assert not result['data_segments_in_address_order']
        assert result['overlapping_data_segments'] == 0
        assert result['data_zero_bytes'] == 24
        assert result['zero_runs']['8'] == {'count': 2, 'bytes': 24}
        assert result['zero_runs']['16'] == {'count': 1, 'bytes': 16}
        path.write_bytes(module[:-1])
        try:
            analyze(path)
        except ValueError:
            pass
        else:
            raise AssertionError('Truncated module was accepted')
    print('Read-only diagnostic fixtures passed')


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('This diagnostic runs only on the disposable hosted runner')
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    if sys.argv[1:] == ['--self-test']:
        self_test()
        return
    if len(sys.argv) > 1:
        print(json.dumps(analyze(pathlib.Path(sys.argv[1])), indent=2))
        return
    deploy.ROOT.mkdir(parents=True)
    deploy.EVIDENCE.mkdir()
    deploy.PACKAGE.mkdir()
    proof = deploy.verified_proof()
    assert proof is not None
    original = deploy.PACKAGE / 'grafana.wasm'
    process = subprocess.run([sys.executable, __file__, str(original)],
                             text=True, capture_output=True, timeout=180)
    if process.returncode:
        raise RuntimeError(deploy.safe(process.stderr[-3000:]))
    result = json.loads(process.stdout)
    result.update({'parent_proof_run': proof['id'], 'parent_proof_sha': proof['head_sha'],
                   'wasm_sha256': deploy.digest(original)})
    (deploy.EVIDENCE / 'size-diagnostic.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)


if __name__ == '__main__':
    main()
