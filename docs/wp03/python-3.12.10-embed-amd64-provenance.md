# WP03 candidate runtime provenance — CPython 3.12.10 Windows AMD64

**Status: candidate investigated, not activated.** The trusted runtime pin remains unset. This note records provenance facts available from official Python.org release artifacts and the outstanding independent review. It does not authorize runtime execution, project execution, package installation, or a native harness run.

## Official artifact identity

- Release: CPython 3.12.10, released 2025-04-08.
- Artifact: [Windows embeddable package (64-bit)](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip)
- Archive SHA-256 published in Python.org's [SPDX SBOM](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.spdx.json) and bound in the official Sigstore hashedrekord: `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3`.
- The Python.org release table lists MD5 `fe8ef205f2e9c3ba44d0cf9954e1abd3` and publishes a [Sigstore bundle](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.sigstore), [SPDX SBOM](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.spdx.json), and [detached PGP signature](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.asc). The fetched Sigstore bundle's certificate SAN identifies `thomas@python.org`; its Rekor entry records the same artifact digest. The SBOM's CPython package entry independently records the same SHA-256 and `PSF-2.0` concluded license. These are provenance materials; this workspace has not independently verified the Sigstore certificate chain, Rekor inclusion proof, or detached PGP signature.
- Official listing size: 10.6 MB (the directory listing reports 11,133,606 bytes).
- Python 3.12.10 is the last full-maintenance Python 3.12 release; the official release page says later 3.12 releases are security-fixes-only. That age/security status is an explicit review consideration, not a recommendation to upgrade or substitute a non-official runtime.

## License obligations

The official SBOM identifies CPython under PSF-2.0 and lists bundled third-party components. Python.org's licensing FAQ says a redistributed bundled Python must retain code copyright notices and include the PSF License and the other licenses in Python's license stack. Before any redistribution, review the complete archive/SBOM license inventory and preserve all required notices and license texts; this note is not legal advice.

## Runtime inventory and manifest status

The archive itself could not be downloaded into this workspace: the tool environment allows outbound host access only to GitHub, npm, and PyPI domains, while the official ZIP is hosted at `python.org`. Fetching the binary ZIP through the page reader returned HTTP 500. Consequently, **no extracted file inventory, per-file sizes/hashes, deterministic AETHER manifest, or manifest digest is asserted here**. The SBOM is package-level (`files` is empty) and cannot substitute for the required complete extracted-tree inventory. No third-party mirror or arbitrary development interpreter was used.

The expected Windows embeddable startup components to verify from the official archive are `python.exe`, `python312.dll`, and `python312._pth`; the manifest entrypoint candidate is `python.exe`. These names are preparation leads only, not a verified archive inventory or approved startup configuration. Check the `python312._pth` configuration exactly as extracted and document every modification; do not enable site loading or add packages. The harness manifest schema is `aether.candidate-runtime.v1`, candidate ID `wp03-appcontainer-fixed-synthetic-v1`, with exact keys `schema`, `candidate_id`, `entrypoint`, and `files`; each file row requires `path`, `sha256`, `size`, and a supported role. The complete file set must include interpreter, DLL, library, and startup_config roles and pass `TrustedRuntimeManifest.verify_tree`.

## Reproducible, non-executing preparation procedure

Run this only on a trusted preparation machine after independently reviewing the Python.org provenance bundle and deciding how to transfer the official archive into an isolated staging directory. Do not execute anything from the archive.

1. Download the exact official ZIP URL above; verify its SHA-256 equals `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3`. Also validate the official Sigstore bundle and Rekor proof (and/or detached signature against an independently obtained PSF release key). Record verifier versions, trust roots, and complete output.
2. Extract with a ZIP library in a non-executing preparation script into a new empty directory. Reject absolute paths, `..`, alternate separators, case/Unicode path collisions, symlinks/reparse points, non-regular entries, duplicate names, and any entry exceeding explicit per-file/total-size limits. Do not invoke `python.exe`, import modules, install packages, or run project code.
3. Enumerate every extracted regular file in normalized UTF-8 slash-relative-path order. Record byte size and SHA-256. Assign `interpreter` to the verified entrypoint, `startup_config` to the verified `python312._pth` file, `dll` to PE DLLs, and `library` to remaining runtime files. Review/resolve ambiguous PE or data-file roles manually, retaining the full inventory.
4. Emit canonical UTF-8 JSON with LF and a final LF, fixed key order `schema`, `candidate_id`, `entrypoint`, `files`; file rows use key order `path`, `sha256`, `size`, `role` and the sorted inventory. Use `python.exe` only after confirming it is the archive's intended interpreter entry. Hash the exact manifest bytes with SHA-256 and record the result.
5. Independently reproduce the extraction and manifest on a second machine/toolchain, compare archive hash, inventory, manifest bytes, and manifest digest. Have a reviewer inspect provenance, licenses, startup config, all entries, and the reproducibility evidence. Only after explicit review may the pin be configured; a download/hash match alone is insufficient.

**Current decision:** no manifest digest is pinned, no archive extracted, no runtime executed, no Python package installed, and no Windows harness run. The owner-provided Windows export probe remains API-availability preflight only (`isolationVerified=false`).
