# Experimental Grafana Wasmer port

This is a reproducible portability investigation of Grafana 13.4.0
(`4382f47d9e675888cc1d547a3c6dd559b255a358`) with Go 1.27.4 and Wasmer 7.6.0.
The actual Wasm backend passed all 16 API assertions, including MySQL-backed
restart persistence, in [run 49987708139](https://github.com/r33drichards/grafana-wasmer/actions/runs/49987708139).
Automatic Edge deployment is configured in [deploy/README.md](deploy/README.md),
but the attempted registry upload was rejected at its 512 MiB complete-package
limit. No Wasmer application or database was deployed. Runtime proof alone does
not establish Edge compatibility.

## Original binary release

The original tested build is publicly available as the experimental prerelease
[build-49987708139](https://github.com/r33drichards/grafana-wasmer/releases/tag/build-49987708139).
Download `grafana-network.wasm.gz`: 143,856,583 bytes compressed, expanding to
the unchanged **701,649,612-byte (669.15 MiB)** Wasm module. The release includes
checksums, API evidence, exact source links, and the optional Linux x86-64
Wasmer 7.6.0 precompiled artifact. It is a backend artifact, not a standalone
Grafana distribution; matching frontend assets, configuration, and an external
database are required. No rebuild or bytecode optimization was performed for
this publication.

The full backend compiles to a 670 MiB Wasm module. Dependency ports retain
MySQL/PostgreSQL authorization logic and return errors for unsupported SQLite,
file-locking, and memory-mapped storage operations; they do not fake success.
A target-only Go overlay provides real WASIX TCP/DNS and corrects a polling
timeout mismatch. Separate processes have verified MySQL/TLS persistence,
certificate-verified outbound HTTPS, and 24/24 inbound HTTP requests.

Loading the full module exceeded an 8 GiB test machine's available memory.
The manually dispatched workflow uses a standard 16 GB public GitHub runner to
compile and test the actual Wasm backend, not a native Grafana substitute.
Run [49961086134](https://github.com/r33drichards/grafana-wasmer/actions/runs/49961086134)
reproduced the Wasm build and completed Wasmer Cranelift compilation. Grafana
started, but exited because its MySQL TLS configuration lacked an explicit CA
file. The fixture now exports its public CA into Grafana's test configuration.
Run [49970522314](https://github.com/r33drichards/grafana-wasmer/actions/runs/49970522314)
passed both compilation stages and logged successful unified-storage MySQL
migrations, then timed out during API-server initialization before HTTP readiness.
Authentication, dashboard/query, and restart checks were not reached.
Diagnostic run [49977194983](https://github.com/r33drichards/grafana-wasmer/actions/runs/49977194983)
passed both compilation stages, then timed out before HTTP readiness. All three
stack samples showed a runnable Go signal receiver alongside delayed MySQL
reads. Go's WASI target has no native signals; its signal wait busy-yields,
keeping the single-threaded scheduler runnable ahead of network polling.
The WASI-only lifecycle guard avoids registering this unsupported receiver.
Native builds retain signal-driven shutdown and reload. On WASI, **the host
controls termination; native-signal graceful shutdown and SIGHUP reload are not
supported**.
Before the next full rebuild, CI requires a small Wasm A/B probe: an unguarded
signal receiver must reproduce a TCP read timeout, while omitting unsupported
signals must pass 24 delayed round trips over four external TCP connections.
The native echo process is only a network fixture, never a Grafana substitute.
Run [49984431568](https://github.com/r33drichards/grafana-wasmer/actions/runs/49984431568)
passed that A/B regression (unguarded read timed out; guarded case completed
24 round trips), both compilation stages, and the actual backend's first-start
database health, negative/positive authentication, dashboard save/load and
datasource query checks. The signal guard therefore recovered initial startup.
Restart then failed with `sock_bind: Address already in use`; the first process
group was already empty. This historical failure was fixed in the later run above.

The socket overlay lacked native Go's default listener `SO_REUSEADDR` setting.
It now sets WASIX `ReuseAddr` before binding and propagates errors; it does not
enable `ReusePort`, change the HTTP port, or wait out TCP's TIME_WAIT interval.
The pinned definitions are [Go's listener defaults](https://github.com/golang/go/blob/go1.27.4/src/net/sockopt_linux.go)
and [Wasmer's socket-option ABI](https://github.com/wasmerio/wasmer/blob/v7.6.0/lib/wasi-types/src/wasi/bindings.rs).
A mandatory remote preflight runs three separate Wasm listeners consecutively
on the same address, byte-checks each exchange against a native client, observes
server-side TIME_WAIT, and requires a concurrent listener to fail specifically
with address-in-use. Run 49987708139 passed this restart fix and the complete
backend persistence test. Existing authentication assertions are unchanged.
Bounded Go stack/heap samples remain enabled. The harness cleanup fix is now
verified: timeout and Wasmer shared the wrapper's process group, which was empty
after termination; the runner reported no individual orphan process IDs.
Its loopback-only TLS fixture still uses
`skip-verify`, so this test does not establish certificate-chain verification.
It tests rejection of anonymous and incorrect-password access, authenticated
login, dashboard storage, a built-in datasource query, and restart persistence.
The workflow initially preserves successful binary artifacts as unpublished
draft releases. The original `build-49987708139` was explicitly published on
2026-12-18; later proofs still require a separate publication decision.

## Reproduce on a sufficiently sized remote machine

Set `GRAFANA_PORT_ROOT` to an empty work directory, then run `python3 ci/reproduce.py`.
It verifies toolchain checksums and the exact upstream commit, applies the nine
dependency patches in `reproduction-patches.json`, and builds Grafana with the
overlay. All changes stay in that work directory. The original Go toolchain and
downloaded module sources are not modified.

The runtime test needs Docker for a loopback-only, disposable MySQL fixture and
the matching official Grafana frontend assets. It generates private test-only
credentials, never includes them in artifacts, and removes its database container
and volume when finished. Native executable plugins are not automatically
portable. Full Grafana feature compatibility is not established by this smoke test.

## Source and licenses

Grafana is AGPL-3.0-only: https://github.com/grafana/grafana/tree/4382f47d9e675888cc1d547a3c6dd559b255a358
Dependency versions and all modifications are recorded in the patch manifest.
The overlay preserves upstream Go source headers when generating modified files.
The deployment directory contains no credentials or guessed account owner.
The runtime-proof job never provisions an app. The separate deployment workflow
uses the authenticated account and provisions Wasmer-managed MySQL.
