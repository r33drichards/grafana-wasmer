# Automatic Wasmer deployment

`Deploy verified Grafana to Wasmer` uses repository Actions secrets
`WASMER_TOKEN`, `GRAFANA_ADMIN_PASSWORD`, and `GRAFANA_SECRET_KEY`. Never put
their values in this repository, workflow inputs, logs, or deployment manifests.
The two Grafana values are durable: rotating the encryption key can invalidate
stored datasource credentials. The workflow preserves existing Wasmer secrets.

Runtime-source pushes to `main` run the complete Wasm/MySQL proof first. Its
successful completion triggers deployment. Deployment-only pushes reuse the
latest successful proof only if all runtime/build/test source inputs match.
A manual dispatch can select an existing successful proof by numeric run ID.
Pull requests and non-main branches cannot deploy or receive deployment secrets.

The hosted runner downloads checksum-verified draft-release artifacts and the
matching official Grafana frontend; it never substitutes a native backend. It
includes the upstream source, port modifications, reproduction instructions,
and licenses under `/public/wasmer-source/index.html`. It validates the WebC
package with pinned Wasmer 7.6.0 before publishing it for Edge deployment.
GitHub binary releases stay drafts.

The authenticated Wasmer account owns app `grafana`. An existing app is only
modified if its description identifies this repository. The first deployment
creates app identity and managed MySQL with initial admin creation and login
disabled; sensitive app variables are installed before enabling login. The
workflow checks a preview's database health, authentication, dashboard storage,
datasource queries, frontend and source availability. A distinct preview must
read the same database records before promotion. Failed live verification
restores the previous active version when one exists. It never deletes the
managed database or upgrades a plan.

Wasmer's current managed-MySQL instructions require TLS without private-CA
chain verification. `ssl_mode=skip-verify` requires encryption but is not
certificate verification. See https://docs.wasmer.io/edge/learn/databases/.
SQL holds durable state; `/tmp` is disposable. Native executable plugins,
native-signal shutdown, and SIGHUP reload are not supported by this WASI port.

The workflow summary records the deployed URL or concrete failure. Passing the
local Wasmer runtime proof alone does not establish Edge compatibility. Admin
login is `grafana-admin`; access to the password must remain private.
