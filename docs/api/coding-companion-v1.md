# Coding Companion RPC v1 (partial implementation)

The current implementation is a private loopback WebSocket listener at `127.0.0.1:47652/aether-coding`, started only after the trusted Electron desktop requests a pairing code over its authenticated child channel. The VS Code extension uses this fixed endpoint. There is no endpoint setting or renderer-selected URL.

## Wire envelope

All frames are canonical UTF-8 JSON and at most 65,536 bytes. The canonical form sorts object keys, removes insignificant whitespace and preserves UTF-8 text. Request/response envelopes contain:

- `kind`: `request` or `response`;
- `v`: integer `1` only;
- `direction`: `c2s` or `s2c`;
- authenticated session id (not present in the initial pairing request/response);
- direction sequence number, random 16-byte lowercase-hex nonce, millisecond timestamp (30-second skew), UUID correlation id;
- fixed method, strict object params/result or bounded error, and lowercase HMAC-SHA256 `mac`.

HMAC covers all envelope fields except `mac`. Each direction has an independent increasing sequence. Reused nonce, wrong session/direction, altered MAC, unsupported protocol version, noncanonical JSON, malformed UUID/schema and oversized frames fail closed.

## Pairing

The trusted desktop channel method `coding.pairing.create` accepts `{}` only. It lazily starts the listener and creates a single-use 128-bit pairing code expiring in five minutes. Electron shows that code in a trusted native dialog and writes it to clipboard only after an explicit copy choice. The extension submits a HMAC-signed `pair.start` request with code as bootstrap key and an ephemeral extension instance id. The backend consumes the code once, issues an independent 256-bit session key and sends it in the HMAC-protected pairing response. The key stays in memory and is erased on disconnect, expiry, workspace change or backend restart.

## Methods

### Extension to backend

- `coding.session.ping`: empty params; returns connection state and the current opaque session id.
- `coding.session.disconnect`: empty params; closes and invalidates this session.
- `coding.editor.notify`: `{event:"workspace_context", evidence:<WorkspaceContextEvidence>}`. Only `user_invoked:true` is accepted. Text fields additionally require `source_consent:true`. Session id must equal the authenticated session. Workspace folders must each match one explicitly registered canonical root, and active editor identity is derived from the registry. This endpoint does not create a task or authorize a write.
- `coding.test.result`: rejected as non-authoritative evidence.

### Backend to extension

The typed method list reserves editor context, preview, open/readback, apply and test operations. The present bridge refuses effectful or unsupported operations. Any native diff is presentation only and cannot authorize an edit.

## Workspace evidence

Evidence is on-demand and contains root URIs, active file URI, editor version, dirty status, encoding/line endings, buffer and disk SHA-256, optional separately consented source/selection, bounded diagnostics, timestamps and data classification. Local file URIs only. Unsupported virtual/remote/untitled resources, secret/protected paths, reparse escapes, ambiguous/multi-root scope and hash mismatches are rejected. Source, comments, diagnostics, manifests and Git outputs are untrusted. No whole-repository export is implicit.

## Deliberate non-capabilities

No terminal, shell, `executeCommand`, generic file RPC, test invocation, Electron approval credential, grant issuance, edit mutation, save, or test-success marking is exposed. This preserves the existing PolicyBroker/ResourceRegistry and Electron trusted gesture boundaries while the Phase 4 effectful path remains default-off.
