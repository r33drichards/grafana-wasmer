# Experimental Grafana Wasmer port

This is a reproducible portability investigation of Grafana 13.4.0
(`4382f47d9e675888cc1d547a3c6dd559b255a358`) with Go 1.27.4 and Wasmer 7.6.0.
**It is not a working Wasmer deployment yet.**

The full backend compiles to a 670 MiB Wasm module. Dependency ports retain
MySQL/PostgreSQL authorization logic and return errors for unsupported SQLite,
file-locking, and memory-mapped storage operations; they do not fake success.
A target-only Go overlay provides real WASIX TCP/DNS and corrects a polling
timeout mismatch. Separate processes have verified MySQL/TLS persistence,
certificate-verified outbound HTTPS, and 24/24 inbound HTTP requests.

Loading the full module exceeded an 8 GiB test machine's available memory.
The manually dispatched workflow uses a standard 16 GB public GitHub runner to
compile and test the actual Wasm backend, not a native Grafana substitute.
It tests rejection of anonymous and incorrect-password access, authenticated
login, dashboard storage, a built-in datasource query, and restart persistence.
Successful binary artifacts are preserved as an **unpublished draft release**.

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
The deployment staging directory deliberately contains no credentials or guessed
account owner. No Wasmer application or database is provisioned by the CI job.
