import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import test from 'node:test';
import { isCodingObservationId } from '../electron/coding-context';

const require = createRequire(import.meta.url);
const { parseServerContextRequest } = require('../../vscode-extension/src/contextRequest.ts') as {
  parseServerContextRequest: (value: unknown) => {
    consentToken: string; observationId: string; observationRevision: number; observationDigest: string;
    includeSource: boolean; includeDiagnostics: boolean;
  };
};

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const BACKEND_ROOT = join(REPO_ROOT, 'backend');
const PYTHON = process.env.AETHER_DEV_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');

const BACKEND_SCRIPT = String.raw`
import hashlib, json, sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from aether.coding.bridge import CodingBridge
from aether.coding.transport import ExtensionSession
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry
class Volume:
    def inspect(self, path): return VolumeInfo('interop-volume', VolumeKind.FIXED)
root = Path(sys.argv[2])
source = root / 'sample.py'
data = source.read_bytes()
now = datetime.now(UTC)
registry = ResourceRegistry(volume_inspector=Volume(), windows_semantics=False)
registry.register_root('interop', root, allowed_capabilities=frozenset({'fs.read_file'}))
session = ExtensionSession('a'*32, b'k'*32, 'b'*32, '', now, now + timedelta(minutes=10))
bridge = CodingBridge(registry)
evidence = {
  'session_id': session.session_id,
  'user_invoked': False,
  'source_consent': False,
  'include_diagnostics': False,
  'workspace_folders': [root.as_uri()],
  'active_editor_uri': source.as_uri(),
  'document_version': 1,
  'dirty': False,
  'line_ending': 'lf',
  'encoding': 'utf-8',
  'buffer_sha256': hashlib.sha256(data).hexdigest(),
  'disk_sha256': hashlib.sha256(data).hexdigest(),
  'observed_at': now.isoformat(),
}
bridge.handle(session, 'coding.editor.notify', {'event':'workspace_context','evidence':evidence})
item = bridge.context_sessions((session,))[0]
print(json.dumps(item), flush=True)
reply = json.loads(sys.stdin.readline())
grant = bridge.authorize_context(session,
  observation_id=reply['observationId'],
  observation_revision=reply['observationRevision'],
  observation_digest=reply['observationDigest'],
  include_source=False, include_diagnostics=False)
print(json.dumps({'status':grant['status'],'observationId':grant['observationId']}), flush=True)
`;

test('backend observation id survives Electron and VS Code validators and authorizes back in the same bridge', { timeout: 30_000 }, async (t) => {
  const backendProbe = spawnSync(PYTHON, ['-c', 'import pydantic'], { encoding: 'utf8' });
  if (backendProbe.status !== 0) {
    t.skip('backend test dependencies unavailable; set AETHER_DEV_PYTHON to backend/.venv/bin/python');
    return;
  }
  const fixture = mkdtempSync(join(tmpdir(), 'aether-observation-interop-'));
  mkdirSync(fixture, { recursive: true });
  writeFileSync(join(fixture, 'sample.py'), 'answer = 42\n', 'utf8');
  const child = spawn(PYTHON, ['-P', '-I', '-B', '-c', BACKEND_SCRIPT, BACKEND_ROOT, fixture], {
    stdio: ['pipe', 'pipe', 'pipe'],
    env: { ...process.env, PATH: process.env.PATH ?? dirname(PYTHON) },
  });
  const stdout = child.stdout;
  const stderr: Buffer[] = [];
  child.stderr.on('data', (chunk: Buffer) => stderr.push(chunk));
  const lines: string[] = [];
  let buffered = '';
  stdout.setEncoding('utf8');
  stdout.on('data', (chunk: string) => {
    buffered += chunk;
    for (;;) {
      const newline = buffered.indexOf('\n');
      if (newline < 0) break;
      lines.push(buffered.slice(0, newline));
      buffered = buffered.slice(newline + 1);
    }
  });
  try {
    const first = await new Promise<string>((resolveLine, reject) => {
      const timeout = setTimeout(() => reject(new Error('backend observation timed out')), 10_000);
      const check = (): void => {
        if (lines.length) { clearTimeout(timeout); resolveLine(lines.shift()!); return; }
        if (child.exitCode !== null) { clearTimeout(timeout); reject(new Error(Buffer.concat(stderr).toString('utf8'))); return; }
        setTimeout(check, 5);
      };
      check();
      child.once('error', (error) => { clearTimeout(timeout); reject(error); });
    });
    const observed = JSON.parse(first) as Record<string, unknown>;
    assert.equal(isCodingObservationId(observed.observationId), true, 'Electron validator accepts backend-generated id');
    const request = parseServerContextRequest({
      consentToken: 'c'.repeat(32),
      observationId: observed.observationId,
      observationRevision: observed.observationRevision,
      observationDigest: observed.observationDigest,
      includeSource: false,
      includeDiagnostics: false,
    });
    child.stdin.write(`${JSON.stringify({
      observationId: request.observationId,
      observationRevision: request.observationRevision,
      observationDigest: request.observationDigest,
    })}\n`);
    const second = await new Promise<string>((resolveLine, reject) => {
      const timeout = setTimeout(() => reject(new Error('backend authorization timed out')), 10_000);
      const check = (): void => {
        if (lines.length) { clearTimeout(timeout); resolveLine(lines.shift()!); return; }
        if (child.exitCode !== null) { clearTimeout(timeout); reject(new Error(Buffer.concat(stderr).toString('utf8'))); return; }
        setTimeout(check, 5);
      };
      check();
    });
    const accepted = JSON.parse(second) as { status: string; observationId: string };
    assert.equal(accepted.status, 'authorized');
    assert.equal(accepted.observationId, observed.observationId);
  } finally {
    child.kill();
    rmSync(fixture, { recursive: true, force: true });
  }
});
