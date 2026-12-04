/**
 * Deterministic VSIX artifact identity (WP03 Checkpoint 13).
 *
 * An acceptance procedure that says "record the artifact identity before
 * launch" is unverifiable unless building the same extension content twice
 * yields the same digest. `vsce package` stamps the archive-level entries
 * with the packaging clock, so raw `.vsix` digests differ every run. These
 * tests pin the canonicalization contract that removes that variance and
 * that the verify mode really fails on tampering.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';

// Compiled to CommonJS (`tsconfig.json` module: commonjs), so `__dirname`
// already points at `dist/test`; the canonicalizer lives in the source tree.
const ROOT = resolve(__dirname, '..', '..');
const SCRIPT = join(ROOT, 'scripts', 'canonicalize-vsix.mjs');

/** Run the canonicalizer, returning { status, stdout, stderr }. */
function run(args: string[]): { status: number; stdout: string; stderr: string } {
  try {
    const stdout = execFileSync(process.execPath, [SCRIPT, ...args], {
      cwd: ROOT, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'],
    });
    return { status: 0, stdout, stderr: '' };
  } catch (error) {
    const failure = error as { status?: number; stdout?: string; stderr?: string };
    return { status: failure.status ?? 1, stdout: failure.stdout ?? '', stderr: failure.stderr ?? '' };
  }
}

/** Minimal stored-entry ZIP writer, so the test does not depend on vsce. */
function buildZip(entries: Array<{ name: string; data: Buffer; dosTime: number }>): Buffer {
  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const entry of entries) {
    const name = Buffer.from(entry.name, 'utf8');
    const crcTable: number[] = [];
    for (let n = 0; n < 256; n += 1) {
      let c = n;
      for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      crcTable[n] = c >>> 0;
    }
    let crc = 0xffffffff;
    for (const byte of entry.data) crc = crcTable[(crc ^ byte) & 0xff]! ^ (crc >>> 8);
    crc = (crc ^ 0xffffffff) >>> 0;

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0, 6);
    local.writeUInt16LE(0, 8); // stored
    local.writeUInt16LE(entry.dosTime & 0xffff, 10);
    local.writeUInt16LE(0x0021, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(entry.data.length, 18);
    local.writeUInt32LE(entry.data.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    locals.push(local, name, entry.data);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0, 8);
    central.writeUInt16LE(0, 10);
    central.writeUInt16LE(entry.dosTime & 0xffff, 12);
    central.writeUInt16LE(0x0021, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(entry.data.length, 20);
    central.writeUInt32LE(entry.data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(offset, 42);
    centrals.push(central, name);
    offset += local.length + name.length + entry.data.length;
  }
  const centralBuffer = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralBuffer.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, centralBuffer, end]);
}

test('canonicalization removes packaging-clock variance', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-'));
  try {
    const payload = Buffer.from('{"name":"aether-private-companion"}\n', 'utf8');
    // Same content, different timestamps: the raw archives differ.
    const early = buildZip([{ name: 'extension/package.json', data: payload, dosTime: 0x1000 }]);
    const late = buildZip([{ name: 'extension/package.json', data: payload, dosTime: 0x7f00 }]);
    assert.notEqual(
      createHash('sha256').update(early).digest('hex'),
      createHash('sha256').update(late).digest('hex'),
      'test fixture must produce differing raw archives',
    );
    writeFileSync(join(scratch, 'early.vsix'), early);
    writeFileSync(join(scratch, 'late.vsix'), late);

    for (const name of ['early', 'late']) {
      const result = run([join(scratch, `${name}.vsix`), '--out', scratch]);
      assert.equal(result.status, 0, result.stderr);
    }
    const canonical = (name: string) => createHash('sha256')
      .update(readFileSync(join(scratch, `${name}.canonical.vsix`)))
      .digest('hex');
    assert.equal(canonical('early'), canonical('late'),
      'identical content must canonicalize to an identical digest');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('verify fails on tampered content and passes on the recorded identity', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-verify-'));
  try {
    const payload = Buffer.from('original\n', 'utf8');
    const archive = buildZip([{ name: 'extension/payload.txt', data: payload, dosTime: 0x1000 }]);
    const source = join(scratch, 'source.vsix');
    writeFileSync(source, archive);
    assert.equal(run([source, '--out', scratch]).status, 0);

    const canonicalPath = join(scratch, 'source.canonical.vsix');
    const inventoryPath = join(scratch, 'source.inventory.json');
    const good = run(['--verify', canonicalPath, '--inventory', inventoryPath]);
    assert.equal(good.status, 0, good.stderr);
    assert.match(good.stdout, /VERIFY OK/);

    // Tamper with the payload and re-canonicalize: content digest must change
    // and verification against the recorded inventory must fail.
    const tampered = buildZip([{ name: 'extension/payload.txt', data: Buffer.from('tampered\n'), dosTime: 0x1000 }]);
    const tamperedPath = join(scratch, 'tampered.vsix');
    writeFileSync(tamperedPath, tampered);
    assert.equal(run([tamperedPath, '--out', scratch]).status, 0);
    const failure = run(['--verify', join(scratch, 'tampered.canonical.vsix'), '--inventory', inventoryPath]);
    assert.equal(failure.status, 1, 'tampered content must fail verification');
    assert.match(failure.stderr, /VERIFY FAILED/);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('an explicit expected digest is enforced', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-expect-'));
  try {
    const archive = buildZip([{ name: 'extension/a.txt', data: Buffer.from('a'), dosTime: 0x1000 }]);
    writeFileSync(join(scratch, 'a.vsix'), archive);
    assert.equal(run([join(scratch, 'a.vsix'), '--out', scratch]).status, 0);
    const canonicalPath = join(scratch, 'a.canonical.vsix');
    const digest = createHash('sha256').update(readFileSync(canonicalPath)).digest('hex');
    assert.equal(run(['--verify', canonicalPath, '--expect', digest]).status, 0);
    assert.equal(run(['--verify', canonicalPath, '--expect', '0'.repeat(64)]).status, 1);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});
