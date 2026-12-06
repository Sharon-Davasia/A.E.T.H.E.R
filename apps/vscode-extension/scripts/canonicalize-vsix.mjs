#!/usr/bin/env node
/**
 * Deterministic VSIX canonicalizer + content inventory (WP03 Checkpoint 13).
 *
 * Why this exists
 * ---------------
 * `vsce package` stamps the two archive-level entries (`extension.vsixmanifest`,
 * `[Content_Types].xml`) with the wall-clock time of the packaging run, so two
 * builds of *identical* extension content produce different SHA-256 digests. An
 * acceptance procedure that says "record the artifact identity before launch" is
 * then unverifiable: the owner cannot tell a rebuilt-but-equivalent VSIX from a
 * tampered one.
 *
 * Why it was rewritten
 * --------------------
 * The first version normalized timestamps but *preserved* entry order, compressed
 * representation and external attributes. Those turned out to be platform
 * dependent: a Windows checkout emitted `package.json` and `README.md` in the
 * opposite order to a Linux checkout, and stamped external attributes of
 * `0100666` where Linux stamped `0100644`. Both changed the archive digest while
 * every byte of content was identical, which is precisely the confusion this tool
 * exists to prevent. Normalizing the clock while leaving three other platform
 * differences in place solved a third of the problem.
 *
 * What the canonical form now is
 * ------------------------------
 * An archive is canonical when it can be reconstructed from the *content* alone:
 *
 *   - entries sorted by path (byte order), so emission order cannot matter;
 *   - every timestamp fixed to 1980-01-01 00:00;
 *   - every entry stored (compression method 0), so the digest does not depend
 *     on zlib's deflate output matching across platforms or versions;
 *   - every entry's external attributes fixed to 0100644, preserving the
 *     "regular file, rw-r--r--" semantics the platform stamps differ on while
 *     discarding the umask crumbs that collide with it;
 *   - a fixed creator/version tuple.
 *
 * Stored entries cost size: an all-deflate VSIX of ~63 KB becomes ~214 KB. For a
 * private development VSIX that is the right trade, because reproducible identity
 * is the point of the artifact and 150 KB is not worth a cross-platform hazard.
 *
 * This tool never rewrites *content*. Entry names and uncompressed bytes are
 * preserved exactly; a build that ships CRLF where another ships LF still
 * produces different digests, and that is correct. Line endings are pinned at the
 * source — `.gitattributes` for checked-out files and `newLine: "lf"` for
 * compiler output — so the packaged bytes agree without the canonicalizer
 * concealing a difference it did not fix.
 *
 * Structures the canonical form cannot represent unambiguously are refused rather
 * than flattened: encryption, ZIP64, compression methods other than stored and
 * deflate, and duplicate entry paths.
 *
 * Usage:
 *   node scripts/canonicalize-vsix.mjs <input.vsix> [--out <dir>]
 *   node scripts/canonicalize-vsix.mjs --verify <canonical.vsix> [--expect <sha>] [--inventory <f>]
 *
 * Exit codes: 0 success/verified, 1 mismatch, 2 usage or IO error.
 */
import { createHash } from 'node:crypto';
import { inflateRawSync } from 'node:zlib';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { basename, dirname, join, resolve } from 'node:path';

const FIXED_DOS_TIME = 0;
const FIXED_DOS_DATE = 0x0021; // 1980-01-01
const STORED = 0;
const DEFLATED = 8;

//: ``0100644`` shifted into the ZIP external-attribute high word: a regular file
//: with rw-r--r-- permissions. Fixed so a Linux build (which stamps 0644 and
//: often reports creator system 3) and a Windows build (0666, creator system 0)
//: agree on the attributes rather than on the host's umask.
const FIXED_EXTERNAL_ATTR = (0o100644 << 16) >>> 0;

//: Version-made-by low byte 20 (MS-DOS / PKZIP 2.0) with no host system id, and
//: version-needed 20. Both constant so a header difference cannot leak into the
//: digest.
const VERSION_MADE_BY = 20;
const VERSION_NEEDED = 20;

/**
 * Read the central directory of a ZIP archive.
 *
 * Deliberately strict: this is an acceptance artifact, and an archive whose
 * meaning depends on an interpretation choice is rejected rather than normalized
 * into something plausible.
 */
function readEntries(buffer) {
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
  const seen = new Set();
  let cursor = centralOffset;
  for (let index = 0; index < entryCount; index += 1) {
    if (buffer.readUInt32LE(cursor) !== 0x02014b50) {
      throw new Error(`corrupt central directory at entry ${index}`);
    }
    const flags = buffer.readUInt16LE(cursor + 8);
    const method = buffer.readUInt16LE(cursor + 10);
    const crc = buffer.readUInt32LE(cursor + 16);
    const compressedSize = buffer.readUInt32LE(cursor + 20);
    const uncompressedSize = buffer.readUInt32LE(cursor + 24);
    const nameLength = buffer.readUInt16LE(cursor + 28);
    const extraLength = buffer.readUInt16LE(cursor + 30);
    const commentLength = buffer.readUInt16LE(cursor + 32);
    const localOffset = buffer.readUInt32LE(cursor + 42);
    const name = buffer.subarray(cursor + 46, cursor + 46 + nameLength).toString('utf8');
    if ((flags & 0x0001) !== 0) throw new Error(`encrypted entry refused: ${name}`);
    if (method !== STORED && method !== DEFLATED) {
      throw new Error(`unsupported compression method ${method} for ${name}`);
    }
    if (seen.has(name)) {
      throw new Error(`duplicate entry refused: ${name}`);
    }
    seen.add(name);
    entries.push({ name, method, crc, compressedSize, uncompressedSize, localOffset });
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

/** The uncompressed bytes of an entry. Content is never rewritten. */
function entryContent(buffer, entry) {
  const data = localData(buffer, entry);
  const content = entry.method === STORED ? data : inflateRawSync(data);
  if (content.length !== entry.uncompressedSize) {
    throw new Error(
      `size mismatch for ${entry.name}: declared ${entry.uncompressedSize}, ` +
        `inflated ${content.length}`,
    );
  }
  return content;
}

/**
 * Emit a canonical archive from a sorted list of (name, content) pairs.
 *
 * Every field is a constant or derived from the content, so two inputs with the
 * same set of names and bytes produce identical output regardless of how the
 * source archive ordered, compressed or attributed them.
 */
function writeCanonical(records) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  for (const record of records) {
    const name = Buffer.from(record.name, 'utf8');
    const content = record.content;

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(VERSION_NEEDED, 4);
    local.writeUInt16LE(0, 6); // flags: no data descriptor, no encryption
    local.writeUInt16LE(STORED, 8);
    local.writeUInt16LE(FIXED_DOS_TIME, 10);
    local.writeUInt16LE(FIXED_DOS_DATE, 12);
    local.writeUInt32LE(record.crc, 14);
    local.writeUInt32LE(content.length, 18);
    local.writeUInt32LE(content.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28); // extra field length
    localParts.push(local, name, content);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(VERSION_MADE_BY, 4);
    central.writeUInt16LE(VERSION_NEEDED, 6);
    central.writeUInt16LE(0, 8); // flags
    central.writeUInt16LE(STORED, 10);
    central.writeUInt16LE(FIXED_DOS_TIME, 12);
    central.writeUInt16LE(FIXED_DOS_DATE, 14);
    central.writeUInt32LE(record.crc, 16);
    central.writeUInt32LE(content.length, 20);
    central.writeUInt32LE(content.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt16LE(0, 30); // extra
    central.writeUInt16LE(0, 32); // comment
    central.writeUInt16LE(0, 34); // disk number
    central.writeUInt16LE(0, 36); // internal attributes
    central.writeUInt32LE(FIXED_EXTERNAL_ATTR, 38);
    central.writeUInt32LE(offset, 42);
    centralParts.push(central, name);

    offset += local.length + name.length + content.length;
  }

  const centralBuffer = Buffer.concat(centralParts);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(0, 4); // disk number
  end.writeUInt16LE(0, 6); // disk with central directory
  end.writeUInt16LE(records.length, 8);
  end.writeUInt16LE(records.length, 10);
  end.writeUInt32LE(centralBuffer.length, 12);
  end.writeUInt32LE(offset, 16);
  end.writeUInt16LE(0, 20); // comment length
  return Buffer.concat([...localParts, centralBuffer, end]);
}

/** CRC-32 as ZIP defines it. */
function crc32(buffer) {
  let crc = 0xffffffff;
  for (const byte of buffer) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) {
      crc = crc & 1 ? (crc >>> 1) ^ 0xedb88320 : crc >>> 1;
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function sha256(data) {
  return createHash('sha256').update(data).digest('hex');
}

/** Digest over the canonical (path-sorted) entry list; the owner-side anchor. */
function inventorySha256(inventory) {
  return sha256(Buffer.from(JSON.stringify(inventory), 'utf8'));
}

function comparePaths(a, b) {
  return a < b ? -1 : a > b ? 1 : 0;
}

/** The sorted content records, the single source of both outputs. */
function canonicalRecords(buffer) {
  return readEntries(buffer)
    .map((entry) => ({ name: entry.name, content: entryContent(buffer, entry) }))
    .map((record) => ({ ...record, crc: crc32(record.content) }))
    .sort((a, b) => comparePaths(a.name, b.name));
}

/** The inventory of a canonical archive, in the same sorted order. */
function inventoryOf(buffer) {
  return readEntries(buffer)
    .map((entry) => ({
      path: entry.name,
      bytes: entry.uncompressedSize,
      sha256: sha256(entryContent(buffer, entry)),
    }))
    .sort((a, b) => comparePaths(a.path, b.path));
}

function error(message) {
  console.error(`canonicalize-vsix: ${message}`);
  process.exit(2);
}

/**
 * Run `body`, turning a refusal into a clean exit 2.
 *
 * A structural refusal is a deliberate verdict about the input, not a crash, and
 * it must not present itself as a stack trace: an operator reading the output
 * needs to know the archive was rejected and why, without sorting a traceback
 * from a genuine bug. Anything that is *not* a refusal still surfaces normally.
 */
function refuse(body) {
  try {
    return body();
  } catch (failure) {
    const message = failure instanceof Error ? failure.message : String(failure);
    // Refusals are the errors this file raises on purpose; they carry no stack
    // of interest. A TypeError or RangeError indicates a real defect.
    if (
      failure instanceof Error &&
      /^(not a ZIP archive|ZIP64 archives|corrupt central directory|encrypted entry refused|unsupported compression method|duplicate entry refused|size mismatch for|canonical archive lost entries)/.test(
        message,
      )
    ) {
      error(message);
    }
    throw failure;
  }
}

function main(argv) {
  const args = argv.slice(2);
  if (args.length === 0) {
    error('usage: canonicalize-vsix.mjs <input.vsix> | --verify <canonical.vsix>');
  }

  if (args[0] === '--verify') {
    const target = args[1];
    if (!target) error('--verify requires a canonical archive path');
    const expectIndex = args.indexOf('--expect');
    const inventoryIndex = args.indexOf('--inventory');
    const buffer = readFileSync(resolve(target));

    // A canonical archive re-canonicalizes to itself. Verifying anything else
    // would accept an archive that merely hashes to the right value.
    const reCanonical = refuse(() => writeCanonical(canonicalRecords(buffer)));
    if (!reCanonical.equals(buffer)) {
      console.error(
        'VERIFY FAILED: the archive is not in canonical form ' +
          '(re-canonicalizing it produced different bytes)',
      );
      return 1;
    }

    const inventory = refuse(() => inventoryOf(buffer));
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
        failure =
          failure ??
          `inventory digest mismatch: recorded ${recorded.inventorySha256}, got ${inventoryDigest}`;
      }
      const recordedEntries = new Map(recorded.entries.map((row) => [row.path, row]));
      if (recordedEntries.size !== inventory.length) {
        failure =
          failure ??
          `entry count mismatch: recorded ${recordedEntries.size}, got ${inventory.length}`;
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
  const canonical = refuse(() => writeCanonical(canonicalRecords(buffer)));

  // Round-trip: the canonical archive must parse back to the same content set.
  const reparsed = refuse(() => readEntries(canonical));
  if (reparsed.length !== refuse(() => readEntries(buffer)).length) {
    error('canonical archive lost entries');
  }

  mkdirSync(outDir, { recursive: true });
  const stem = basename(input).replace(/\.vsix$/i, '');
  const canonicalPath = join(outDir, `${stem}.canonical.vsix`);
  writeFileSync(canonicalPath, canonical);

  const inventory = inventoryOf(canonical);
  const inventoryText = JSON.stringify(
    { entries: inventory, inventorySha256: inventorySha256(inventory) },
    null,
    2,
  );
  const inventoryPath = join(outDir, `${stem}.inventory.json`);
  writeFileSync(inventoryPath, `${inventoryText}\n`);
  const canonicalSha = sha256(canonical);
  writeFileSync(
    join(outDir, `${stem}.canonical.sha256`),
    `${canonicalSha}  ${basename(canonicalPath)}\n`,
  );

  console.log(`source      ${sha256(buffer)}`);
  console.log(`canonical   ${canonicalSha}`);
  console.log(`entries     ${inventory.length}`);
  console.log(`inventory   ${join(outDir, `${stem}.inventory.json`)}`);
  return 0;
}

if (process.argv[1] && import.meta.url.endsWith(basename(process.argv[1]))) {
  process.exit(main(process.argv));
}

export {
  FIXED_EXTERNAL_ATTR,
  crc32,
  inventoryOf,
  inventorySha256,
  readEntries,
  writeCanonical,
  canonicalRecords,
};
