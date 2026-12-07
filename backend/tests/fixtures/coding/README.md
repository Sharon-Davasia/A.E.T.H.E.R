# Coding bug fixtures (synthetic, authored for WP03)

All files are synthetic, contain no user data, secrets, credentials or external dependencies, and are under this repository's test fixture directory. `manifest.json` pins each baseline and expected post-image by SHA-256. These are deterministic proposal/planning fixtures only; they do not prove local-model quality or permit project test execution.

Cases:

- `single_file/`: off-by-one in a pure function, with one intentionally failing pytest test stored as inert `.fixture` input (not executed by the repository test suite).
- `multi_file/`: package implementation + test showing a dependency-aware two-file proposal shape (test input is suffixed `.fixture` so repository pytest does not execute fixture code).
- `line_endings/`: CRLF file with and without final newline; byte fixtures make preservation assertions explicit.
- `dependency_change/`: synthetic pinned dependency metadata change; no package install is authorized.
- `stale_editor/`: baseline resource hash and deliberately stale observation metadata for negative tests.

The fixture tests verify exact diff binding, canonical resource identity, stale pre-image refusal, duplicate alias/dependency rejection and refusal to treat dirty buffers as writable. Test outcomes are simulated/test-harness facts, not evidence of Windows acceptance.
