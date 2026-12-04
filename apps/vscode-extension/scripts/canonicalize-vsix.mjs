#!/usr/bin/env node
/**
 * Deterministic VSIX canonicalizer + content inventory (WP03 Checkpoint 13).
 *
 * Why this exists
 * ---------------
 * `vsce package` stamps the two archive-level entries
 * (`extension.vsixmanifest`, `[Content_Types].xml`) with the wall-clock
 * time of the packaging run, so two builds of *identical* extension
 * content produce different SHA-256 digests. An acceptance procedure that
 * says "record the artifact identity before launch" is then unverifiable:
 * the owner cannot tell a rebuilt-but-equivalent VSIX from a tampered one.
 *
 * This tool rewrites every ZIP entry to a fixed timestamp and emits:
 *
 *   1. `<vsix>.canonical.vsix`  — the deterministic archive
 *   2. `<vsix>.inventory.json`  — per-entry uncompressed SHA-256, size and
 *      path, plus a digest over the inventory itself
 *   3. `<vsix>.canonical.sha256` — the canonical archive's SHA-256
 *
 * Verification reads the *content*, not the packaging clock. Entry order
 * and compression are preserved; only timestamps and the two
 * manifest-generated entries' mtime are normalized.
 *
 * Usage:
 *   node scripts/canonicalize-vsix.mjs <input.vsix> [--out <dir>]
 *   node scripts/canonicalize-vsix.mjs --verify <canonical.vsix> [--inventory <f>]
 *
 * Exit codes: 0 success/verified, 1 mismatch or usage error, 2 IO error.
 */
import { createHash } from 'node:crypto';
import { inflateRawSync } from 'node:zlib';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { basename, dirname, join, resolve } from 'node:path';

const FIXED_DOS_TIME = 1980;
const FIXED_DOS_DATE = 0x0021; // 1980-01-01

/**
 * Re-emit a ZIP using only entries the canonical form can reproduce.
 *
 * We deliberately do not reuse a third-party zip writer: the acceptance
 * artifact must be reproducible from this repository alone, and the subset
 * of the format we need (stored/deflated entries, no ZIP64) is small.
 */
function readEntries(buffer) {
  // Locate End Of Central Directory (EOCD), scanning back over the comment.
  let eocd = -1;
  for (let i = buffer.length - 22; i >= 0 && i >= buffer.length - 22 - 0xffff; i -= 1) {
    if (buffer.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error('not a ZIP archive: no end-of-central-directory record');
  const entryCount = buffer.readUInt16LE(eocd + 10);
  const centralOffset = buffer.readUInt32LE(eocd + 16);
  if (entryCount === 0xffff || centralOffset === 0xffffffff) {
    throw new Error('ZIP64 archives are not supported by this canonicalizer');
  }

  const entries = [];
  let cursor = centralOffset;
  for (let index = 0; index < entryCount; index += 1) {
    if (buffer.readUInt32LE(cursor) !== 0x02014b50) {
      throw new Error(`corrupt central directory at entry ${index}`);
    }
    const flags = buffer.readUInt16LE(cursor + 8);
    const sourceDosTime = buffer.readUInt16LE(cursor + 12);
    const sourceDosDate = buffer.readUInt16LE(cursor + 14);
    const method = buffer.readUInt16LE(cursor + 10);
    const crc = buffer.readUInt32LE(cursor + 16);
    const compressedSize = buffer.readUInt32LE(cursor + 20);
    const uncompressedSize = buffer.readUInt32LE(cursor + 24);
    const nameLength = buffer.readUInt16LE(cursor + 28);
    const extraLength = buffer.readUInt16LE(cursor + 30);
    const commentLength = buffer.readUInt16LE(cursor + 32);
    const externalAttr = buffer.readUInt32LE(cursor + 38);
    const localOffset = buffer.readUInt32LE(cursor + 42);
    const name = buffer.subarray(cursor + 46, cursor + 46 + nameLength).toString('utf8');
    if ((flags & 0x0001) !== 0) throw new Error(`encrypted entry refused: ${name}`);
    if (method !== 0 && method !== 8) throw new Error(`unsupported compression for ${name}`);
    entries.push({
      name, method, crc, compressedSize, uncompressedSize, externalAttr, localOffset,
      sourceDosTime, sourceDosDate,
    });
    cursor += 46 + nameLength + extraLength + commentLength;
  }
  return entries;
}

function localData(buffer, entry) {
  const offset = entry.localOffset;
  if (buffer.readUInt32LE(offset) !== 0x04034b50) {
    throw new Error(`corrupt local header for ${entry.name}`);
  }
  const nameLength = buffer.readUInt16LE(offset + 26);
  const extraLength = buffer.readUInt16LE(offset + 28);
  const start = offset + 30 + nameLength + extraLength;
  return buffer.subarray(start, start + entry.compressedSize);
}

/** Build a canonical ZIP with a fixed timestamp on every entry. */
function writeCanonical(entries, buffer) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;
  for (const entry of entries) {
    const data = localData(buffer, entry);
    const name = Buffer.from(entry.name, 'utf8');

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4); // version needed
    local.writeUInt16LE(0, 6); // flags: no data descriptor
    local.writeUInt16LE(entry.method, 8);
    local.writeUInt16LE(FIXED_DOS_TIME, 10);
    local.writeUInt16LE(FIXED_DOS_DATE, 12);
    local.writeUInt32LE(entry.crc, 14);
    local.writeUInt32LE(entry.compressedSize, 18);
    local.writeUInt32LE(entry.uncompressedSize, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    localParts.push(local, name, data);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4); // version made by
    central.writeUInt16LE(20, 6); // version needed
    central.writeUInt16LE(0, 8); // flags
    central.writeUInt16LE(entry.method, 10);
    central.writeUInt16LE(FIXED_DOS_TIME, 12);
    central.writeUInt16LE(FIXED_DOS_DATE, 14);
    central.writeUInt32LE(entry.crc, 16);
    central.writeUInt32LE(entry.compressedSize, 20);
    central.writeUInt32LE(entry.uncompressedSize, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt16LE(0, 30); // extra
    central.writeUInt16LE(0, 32); // comment
    central.writeUInt16LE(0, 34); // disk
    central.writeUInt16LE(0, 36); // internal attrs
    central.writeUInt32LE(entry.externalAttr, 38);
    central.writeUInt32LE(offset, 42);
    centralParts.push(central, name);

    offset += local.length + name.length + data.length;
  }

  const centralBuffer = Buffer.concat(centralParts);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralBuffer.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...localParts, centralBuffer, end]);
}

function sha256(data) {
  return createHash('sha256').update(data).digest('hex');
}

/** Digest over the canonical (path-sorted) entry list; the owner-side anchor. */
function inventorySha256(inventory) {
  return sha256(Buffer.from(JSON.stringify(inventory), 'utf8'));
}

function error(message) {
  console.error(`canonicalize-vsix: ${message}`);
  process.exit(2);
}

function main(argv) {
  const args = argv.slice(2);
  if (args.length === 0) error('usage: canonicalize-vsix.mjs <input.vsix> | --verify <canonical.vsix>');

  if (args[0] === '--verify') {
    const target = args[1];
    if (!target) error('--verify requires a canonical archive path');
    const expectIndex = args.indexOf('--expect');
    const inventoryIndex = args.indexOf('--inventory');
    const buffer = readFileSync(resolve(target));
    const entries = readEntries(buffer);
    const inventory = entries
      .map((entry) => ({
        path: entry.name,
        bytes: entry.uncompressedSize,
        sha256: sha256(inflateEntry(buffer, entry)),
      }))
      .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
    const canonicalSha = sha256(buffer);
    const inventoryDigest = inventorySha256(inventory);
    let failure = null;

    if (expectIndex >= 0) {
      const expected = args[expectIndex + 1];
      if (!expected) error('--expect requires a SHA-256 value');
      if (expected.toLowerCase() !== canonicalSha) {
        failure = `archive digest mismatch: expected ${expected.toLowerCase()}, got ${canonicalSha}`;
      }
    }
    if (inventoryIndex >= 0) {
      const expectedPath = args[inventoryIndex + 1];
      if (!expectedPath) error('--inventory requires a path');
      const recorded = JSON.parse(readFileSync(resolve(expectedPath), 'utf8'));
      if (recorded.inventorySha256 !== inventoryDigest) {
        failure = failure ?? `inventory digest mismatch: recorded ${recorded.inventorySha256}, got ${inventoryDigest}`;
      }
      const recordedEntries = new Map(recorded.entries.map((row) => [row.path, row]));
      if (recordedEntries.size !== inventory.length) {
        failure = failure ?? `entry count mismatch: recorded ${recordedEntries.size}, got ${inventory.length}`;
      }
      for (const row of inventory) {
        const prior = recordedEntries.get(row.path);
        if (!prior) {
          failure = failure ?? `entry not in recorded inventory: ${row.path}`;
          break;
        }
        if (prior.sha256 !== row.sha256 || prior.bytes !== row.bytes) {
          failure = failure ?? `entry content changed: ${row.path}`;
          break;
        }
      }
    }

    console.log(`entries    ${inventory.length}`);
    console.log(`canonical  ${canonicalSha}`);
    console.log(`inventory  ${inventoryDigest}`);
    if (failure !== null) {
      console.error(`VERIFY FAILED: ${failure}`);
      return 1;
    }
    console.log('VERIFY OK');
    return 0;
  }

  const input = resolve(args[0]);
  const outIndex = args.indexOf('--out');
  const outDir = outIndex >= 0 && args[outIndex + 1] ? resolve(args[outIndex + 1]) : dirname(input);
  const buffer = readFileSync(input);
  const entries = readEntries(buffer);
  const canonical = writeCanonical(entries, buffer);

  // Round-trip: the canonical archive must parse to the same entry list.
  const reparsed = readEntries(canonical);
  if (reparsed.length !== entries.length) error('canonical archive lost entries');

  mkdirSync(outDir, { recursive: true });
  const stem = basename(input).replace(/\.vsix$/i, '');
  const canonicalPath = join(outDir, `${stem}.canonical.vsix`);
  writeFileSync(canonicalPath, canonical);

  const inventory = reparsed
    .map((entry) => ({
      path: entry.name,
      bytes: entry.uncompressedSize,
      sha256: sha256(inflateEntry(canonical, entry)),
    }))
    .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const inventoryText = JSON.stringify(
    { entries: inventory, inventorySha256: inventorySha256(inventory) },
    null,
    2,
  );
  const inventoryPath = join(outDir, `${stem}.inventory.json`);
  writeFileSync(inventoryPath, `${inventoryText}\n`);
  const canonicalSha = sha256(canonical);
  writeFileSync(join(outDir, `${stem}.canonical.sha256`), `${canonicalSha}  ${basename(canonicalPath)}\n`);

  console.log(`source      ${sha256(buffer)}`);
  console.log(`canonical   ${canonicalSha}`);
  console.log(`entries     ${inventory.length}`);
  console.log(`inventory   ${join(outDir, `${stem}.inventory.json`)}`);
  return 0;
}

/** Inflate one entry so the inventory hashes content, not compression. */
function inflateEntry(buffer, entry) {
  const data = localData(buffer, entry);
  if (entry.method === 0) return data;
  return inflateRawSync(data);
}

if (process.argv[1] && import.meta.url.endsWith(basename(process.argv[1]))) {
  process.exit(main(process.argv));
}

export { readEntries, writeCanonical };
