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
import { deflateRawSync } from 'node:zlib';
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

/**
 * A minimal ZIP writer, so the tests do not depend on `vsce` or on `zip`.
 *
 * It can emit *stored* and *deflated* entries, arbitrary DOS timestamps, arbitrary
 * external attributes and arbitrary entry order, because those are exactly the
 * four things the canonical form must erase.
 */
type ZipEntry = {
  name: string;
  data: Buffer;
  dosTime?: number;
  dosDate?: number;
  externalAttr?: number;
  method?: 0 | 8;
};

function buildZip(entries: ZipEntry[]): Buffer {
  const crcTable: number[] = [];
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  const crcOf = (data: Buffer): number => {
    let crc = 0xffffffff;
    for (const byte of data) crc = crcTable[(crc ^ byte) & 0xff]! ^ (crc >>> 8);
    return (crc ^ 0xffffffff) >>> 0;
  };

  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const entry of entries) {
    const name = Buffer.from(entry.name, 'utf8');
    const method = entry.method ?? 0;
    const payload = method === 8 ? deflateRawSync(entry.data) : entry.data;
    const crc = crcOf(entry.data);
    const dosTime = entry.dosTime ?? 0x1000;
    const dosDate = entry.dosDate ?? 0x0021;
    const externalAttr = entry.externalAttr ?? 0;

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0, 6);
    local.writeUInt16LE(method, 8);
    local.writeUInt16LE(dosTime & 0xffff, 10);
    local.writeUInt16LE(dosDate & 0xffff, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(payload.length, 18);
    local.writeUInt32LE(entry.data.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    locals.push(local, name, payload);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0, 8);
    central.writeUInt16LE(method, 10);
    central.writeUInt16LE(dosTime & 0xffff, 12);
    central.writeUInt16LE(dosDate & 0xffff, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(payload.length, 20);
    central.writeUInt32LE(entry.data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(externalAttr, 38);
    central.writeUInt32LE(offset, 42);
    centrals.push(central, name);
    offset += local.length + name.length + payload.length;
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

/** The canonical bytes for an archive, via the real tool. */
function canonicalize(scratch: string, name: string, archive: Buffer): string {
  const source = join(scratch, `${name}.vsix`);
  writeFileSync(source, archive);
  const result = run([source, '--out', scratch]);
  assert.equal(result.status, 0, result.stderr);
  return join(scratch, `${name}.canonical.vsix`);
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

    const canonical = (name: string, archive: Buffer) => createHash('sha256')
      .update(readFileSync(canonicalize(scratch, name, archive)))
      .digest('hex');
    assert.equal(canonical('early', early), canonical('late', late),
      'identical content must canonicalize to an identical digest');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

/**
 * The four platform differences observed between a Linux and a Windows build of
 * the same extension content.
 *
 * Before this contract, each of them changed the canonical digest while every
 * byte of content was identical. The Windows build emitted `package.json` before
 * `README.md` and stamped external attributes of 0100666; Linux ordered them the
 * other way and stamped 0100644. A canonical form that leaves either in place
 * reports a content change that did not happen.
 */
test('equivalent content with different ordering canonicalizes identically', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-order-'));
  try {
    const a = Buffer.from('alpha\n', 'utf8');
    const b = Buffer.from('bravo\n', 'utf8');
    const forward = buildZip([
      { name: 'extension/a.txt', data: a },
      { name: 'extension/b.txt', data: b },
    ]);
    const reverse = buildZip([
      { name: 'extension/b.txt', data: b },
      { name: 'extension/a.txt', data: a },
    ]);
    assert.notEqual(
      createHash('sha256').update(forward).digest('hex'),
      createHash('sha256').update(reverse).digest('hex'),
      'test fixture must produce differing raw archives',
    );
    const one = readFileSync(canonicalize(scratch, 'forward', forward));
    const two = readFileSync(canonicalize(scratch, 'reverse', reverse));
    assert.deepEqual(one, two, 'entry order must not affect the canonical bytes');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('equivalent content with different compression canonicalizes identically', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-method-'));
  try {
    // Long and repetitive, so stored and deflated differ substantially in size.
    const payload = Buffer.from('repetition repetition repetition\n'.repeat(40), 'utf8');
    const stored = buildZip([{ name: 'extension/p.txt', data: payload, method: 0 }]);
    const deflated = buildZip([{ name: 'extension/p.txt', data: payload, method: 8 }]);
    assert.notEqual(stored.length, deflated.length, 'test fixture must differ in size');
    const one = readFileSync(canonicalize(scratch, 'stored', stored));
    const two = readFileSync(canonicalize(scratch, 'deflated', deflated));
    assert.deepEqual(one, two, 'compression must not affect the canonical bytes');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('equivalent content with different external attributes canonicalizes identically', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-attrs-'));
  try {
    const payload = Buffer.from('payload\n', 'utf8');
    // 0100644 (Linux) versus 0100666 (Windows checkout), as observed in practice.
    const linux = buildZip([{ name: 'extension/p.txt', data: payload, externalAttr: (0o100644 << 16) >>> 0 }]);
    const windows = buildZip([{ name: 'extension/p.txt', data: payload, externalAttr: (0o100666 << 16) >>> 0 }]);
    assert.notEqual(
      createHash('sha256').update(linux).digest('hex'),
      createHash('sha256').update(windows).digest('hex'),
      'test fixture must produce differing raw archives',
    );
    const one = readFileSync(canonicalize(scratch, 'linux', linux));
    const two = readFileSync(canonicalize(scratch, 'windows', windows));
    assert.deepEqual(one, two, 'external attributes must not affect the canonical bytes');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('all four differences at once still canonicalize identically', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-all-'));
  try {
    const one = Buffer.from('one\n', 'utf8');
    const two = Buffer.from('two\n'.repeat(30), 'utf8');
    const linux = buildZip([
      { name: 'extension/a.txt', data: one, dosTime: 0x1000, externalAttr: (0o100644 << 16) >>> 0, method: 0 },
      { name: 'extension/b.txt', data: two, dosTime: 0x2000, externalAttr: (0o100644 << 16) >>> 0, method: 0 },
    ]);
    const windows = buildZip([
      { name: 'extension/b.txt', data: two, dosTime: 0x7f00, externalAttr: (0o100666 << 16) >>> 0, method: 8 },
      { name: 'extension/a.txt', data: one, dosTime: 0x7f11, externalAttr: (0o100666 << 16) >>> 0, method: 8 },
    ]);
    const left = readFileSync(canonicalize(scratch, 'linux', linux));
    const right = readFileSync(canonicalize(scratch, 'windows', windows));
    assert.deepEqual(left, right);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('content differences are preserved, not smoothed over', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-content-'));
  try {
    // CRLF versus LF is a *content* difference. The canonicalizer must report it
    // rather than normalizing it away: line endings are pinned at the source so
    // the packaged bytes agree, not concealed here.
    const lf = buildZip([{ name: 'extension/p.txt', data: Buffer.from('a\nb\n', 'utf8') }]);
    const crlf = buildZip([{ name: 'extension/p.txt', data: Buffer.from('a\r\nb\r\n', 'utf8') }]);
    const one = readFileSync(canonicalize(scratch, 'lf', lf));
    const two = readFileSync(canonicalize(scratch, 'crlf', crlf));
    assert.notDeepEqual(one, two, 'a real content difference must survive canonicalization');
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('an ambiguous archive is refused rather than normalized', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-refuse-'));
  try {
    const data = Buffer.from('x', 'utf8');
    const duplicated = buildZip([
      { name: 'extension/same.txt', data },
      { name: 'extension/same.txt', data },
    ]);
    writeFileSync(join(scratch, 'dupe.vsix'), duplicated);
    const result = run([join(scratch, 'dupe.vsix'), '--out', scratch]);
    assert.equal(result.status, 2, 'a duplicate entry path must be refused');
    assert.match(result.stderr, /duplicate entry refused/);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
});

test('a non-canonical archive cannot pass verification by hashing correctly', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'aether-vsix-canonform-'));
  try {
    // An archive whose entries are already correct but whose *form* is not
    // canonical (deflated, timestamped). Verifying it must fail even though its
    // content inventory matches, because "canonical" is a property of the bytes.
    const payload = Buffer.from('payload\n', 'utf8');
    const nonCanonical = buildZip([{ name: 'extension/p.txt', data: payload, method: 8, dosTime: 0x1000 }]);
    writeFileSync(join(scratch, 'raw.vsix'), nonCanonical);
    const digest = createHash('sha256').update(nonCanonical).digest('hex');
    const result = run(['--verify', join(scratch, 'raw.vsix'), '--expect', digest]);
    assert.equal(result.status, 1, 'a correct digest of a non-canonical archive must be refused');
    assert.match(result.stderr, /not in canonical form/);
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
