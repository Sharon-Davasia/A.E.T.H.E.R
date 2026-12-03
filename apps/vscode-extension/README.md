# AETHER Private VS Code Companion

Private, manually packaged development extension; it is not published to the Marketplace. The companion currently supports an explicitly invoked, evidence-only pairing and bounded context inspection. It does **not** approve or apply edits, save documents, run project tests, invoke commands/terminals, or call a model.

## Requirements

- VS Code desktop `^1.95.0` (local `file:` workspaces only; remote, virtual and untitled resources are refused).
- Node.js 22 for development/packaging (the pinned `@vscode/vsce` is a dev dependency).
- AETHER desktop/backend candidate with the companion transport enabled; fixed loopback endpoint `ws://127.0.0.1:47652/aether-coding`.

## Local development

```sh
npm ci
npm test
npm run build
code --extensionDevelopmentPath "$PWD"
```

On Windows PowerShell, use `npm.cmd ci`, `npm.cmd test`, `npm.cmd run build`, then launch a separate VS Code development host with `code.cmd --extensionDevelopmentPath $PWD`. The extension host must use a trusted synthetic workspace for acceptance tests.

## Pairing and use

1. Start the reviewed AETHER desktop/backend candidate and register the intended project root in the desktop project workflow.
2. In AETHER, select **Pair private VS Code companion…**. The trusted native dialog explicitly asks whether to copy a 5-minute one-time pairing code. The code is written to the clipboard only after choosing **Copy pairing code** and is cleared after expiry only if the clipboard still contains that same code.
3. In the separate VS Code window, run **AETHER: Connect Companion**, paste the code, and confirm the evidence-only pairing prompt.
4. Run **AETHER: Inspect Workspace Context**. Choose metadata/diagnostics only, or separately consent to include bounded active-document text and selection. No editor content is collected in the background.
5. Run **AETHER: Disconnect Companion** when finished. Workspace-folder changes also disconnect and invalidate the credential.

The status bar and command palette expose connection state. A successful pairing means only that this extension holds an evidence-transport credential; it is not consent to read content, approval to mutate, or permission to run tests.

## Private VSIX packaging

```sh
npm ci
npm test
npm run build
npm run package:vsix
```

The result is `aether-private-companion-0.1.0.vsix` in this directory. Review its SHA-256, manifest, dependency lock, licence inventory and exact candidate compatibility before transfer. Do not install a VSIX from an unreviewed build. `UNLICENSED` / private is deliberate until AETHER's distribution licence is decided.

## Transport decision and threat boundary

The companion uses **WebSocket over IPv4 loopback**, not a named pipe. The existing trusted Python backend supports a process-hosted asynchronous service, and VS Code's Node extension host supports WebSocket clients on Windows. The backend listener is started lazily only when the trusted desktop invokes the pairing operation and binds only to `127.0.0.1`; the extension URL/port are fixed in code, not renderer or configuration supplied. Frames are canonical JSON, max 64 KiB, HMAC-SHA256 authenticated, direction-specific sequence/nonce checked, timestamp checked, and strictly schema/method allowlisted. Pairing is single-use and expires after five minutes; each session gets an independent 256-bit key held in extension/backend memory only. Disconnect, restart or workspace-folder change invalidates the session.

Authentication is **not** an OS sandbox. It does not protect against every malicious process running under the same Windows security identity, local process injection, compromised VS Code extensions, or a user who deliberately discloses the pairing code. Loopback and the per-session MAC do not themselves grant capability authority. The extension never receives the Electron gesture HMAC key or any trusted approval-signing credential. The channel currently accepts only authenticated context notifications and liveness; mutation and test calls are refused/default unavailable.

## Data and privacy

- No backend URL setting, network/LAN binding, remote-model fallback or ordinary credential persistence exists.
- Source and selected text are sent only after a separate, explicit, per-inspection user choice; maximums are 48 KiB and 8 KiB respectively, with deterministic truncation markers.
- Workspace Trust, local file scheme, canonical root containment, path exclusions and backend ResourceRegistry checks apply. Secret-looking names, `.env*`, `.git`, private-key stores, credentials, virtual/remote/untitled files and path escapes are refused or omitted.
- Diagnostics and source are untrusted data. No automatic editor polling, save, native diff authorization, terminal command, test command or shell RPC is exposed.

## Known limitations

- No live model task is yet available from this extension UI; the separately implemented backend `CodingAssistantService` is not wired into an end-user coding surface.
- No trusted Electron approval-to-extension apply bridge; the new coding mutation capability remains default-off.
- Dirty-buffer edits are refused; tests never execute because no verified strong OS isolation profile is available.
- Repository Git evidence requires a registered root explicitly scoped for `coding.inspect.repository`; current project-registration UX does not yet manage this scope.
- Native Windows pairing, VS Code host, extension package and race acceptance are pending. Linux TypeScript build/tests are not Windows acceptance.
