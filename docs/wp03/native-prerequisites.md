# WP03 owner-provided native prerequisites

Recorded from owner-provided Windows evidence; this is not a native harness run or proof of isolation.

- Windows 11 Home Single Language x64, build 26300.
- Python 3.12.10 AMD64.
- Export probe: 34/34 expected exports available; no DLL load errors; exit code 0; `isolationVerified=false`.
- Account preflight: `ElevatedAdministrator=False`, `AdministratorGroupPresent=False`, `PowerShellVersion=5.1.26100.9818`, `Process64Bit=True`.
- Owner passes the preliminary account eligibility check. Native token verification and all independent ACL/process containment checks remain required.
- No effectful native campaign is authorized; none was run.
