/**
 * PowerShell Join-Path INVOCATION contract (P5-B07).
 *
 * The owner hit an interactive hang: a malformed outer Join-Path with a
 * missing ChildPath after StagePackageUpdate.  Such an invocation PARSES
 * fine - PowerShell prompts for the missing parameter at runtime instead.
 * A parse-only regression would stay green while the hang remains, so this
 * test validates INVOCATIONS: every Join-Path in the repository's
 * PowerShell surface must supply both -Path and -ChildPath (positionally
 * or by name), and the detector is self-proven to catch the exact defect
 * class (invalid parameter invocation) on a synthetic case.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');

function collectPs1(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === '.venv' || entry === '.git' ||
        entry === 'dist' || entry === 'out' || entry === 'build') {
      continue;
    }
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      collectPs1(full, out);
    } else if (entry.toLowerCase().endsWith('.ps1')) {
      out.push(full);
    }
  }
  return out;
}

interface BadInvocation {
  line: number;
  snippet: string;
}

/**
 * Detect Join-Path invocations that do not supply both parameters.
 * Catches invalid PARAMETER INVOCATION (the defect class), not parse errors:
 * an invocation ending the command line with fewer than two arguments (or a
 * named invocation missing -Path/-ChildPath) is reported even though it is
 * syntactically valid PowerShell.
 */
function findBadJoinPathInvocations(text: string): BadInvocation[] {
  const problems: BadInvocation[] = [];
  const lines = text.split(/\r?\n/);
  for (let li = 0; li < lines.length; li += 1) {
    const line = lines[li];
    // Strip comments (naive but conservative: '#" outside quotes is rare in
    // these scripts' Join-Path lines).
    const code = line.split('#')[0];
    let idx = code.indexOf('Join-Path');
    while (idx !== -1) {
      // Walk the argument list from here to the end of the command:
      // PowerShell terminates a command at a newline, a ';', or a closing
      // parenthesis that belongs to an enclosing expression.
      let j = idx + 'Join-Path'.length;
      let depth = 0;
      let args = 0;
      let named = false;
      let namedPath = false;
      let namedChild = false;
      let expectArg = true;
      while (j < code.length) {
        const c = code[j];
        if (c === '(') {
          depth += 1;
          if (expectArg && depth === 1) {
            args += 1;
            expectArg = false;
          }
        } else if (c === ')') {
          if (depth === 0) {
            break;
          }
          depth -= 1;
        } else if (depth === 0 && (c === ';' || c === ',' || c === '}')) {
          break;
        } else if (depth === 0 && c === ' ') {
          expectArg = true;
        } else if (depth === 0 && (c === "'" || c === '"')) {
          const quote = c;
          if (expectArg) {
            args += 1;
            expectArg = false;
          }
          j += 1;
          while (j < code.length && code[j] !== quote) {
            j += 1;
          }
        } else if (depth === 0 && c === '-') {
          if (expectArg) {
            named = true;
            const rest = code.slice(j);
            if (/^-Path(\s|$)/.test(rest)) {
              namedPath = true;
            }
            if (/^-ChildPath(\s|$)/.test(rest)) {
              namedChild = true;
            }
            expectArg = false;
          }
        } else if (expectArg) {
          args += 1;
          expectArg = false;
        }
        j += 1;
      }
      const ok = named ? (namedPath && namedChild) : args === 2;
      if (!ok) {
        problems.push({
          line: li + 1,
          snippet: line.trim().slice(0, 160),
        });
      }
      idx = code.indexOf('Join-Path', j);
    }
  }
  return problems;
}

test('detector self-check: invalid Join-Path parameter invocation is caught (not just parse errors)', () => {
  // The exact defect class observed after StagePackageUpdate: an outer
  // Join-Path whose ChildPath argument is missing.  This is a PARSE-VALID
  // line - only invocation-level validation can see it.
  const bad = '$stagedRecord = Join-Path (Join-Path (Join-Path $root \'package-update\') \'staged-record.json\')';
  const found = findBadJoinPathInvocations(bad);
  assert.equal(found.length, 1, `expected exactly one bad invocation, got ${JSON.stringify(found)}`);
  // A named invocation missing -ChildPath is equally invalid.
  const namedBad = '$x = Join-Path -Path $root';
  assert.equal(findBadJoinPathInvocations(namedBad).length, 1);
  // Well-formed forms must NOT be flagged.
  for (const good of [
    "$x = Join-Path $root 'child'",
    "$x = Join-Path (Join-Path $root 'package-update') 'staged-record.json'",
    "$x = Join-Path -Path $root -ChildPath 'child'",
    "$x = Join-Path $root ('name-' + $stamp + '.json')",
  ]) {
    const hits = findBadJoinPathInvocations(good);
    assert.equal(hits.length, 0, `false positive on: ${good} -> ${JSON.stringify(hits)}`);
  }
});

test('repository PowerShell surface: every Join-Path invocation supplies Path and ChildPath', () => {
  const scripts = collectPs1(ROOT).sort();
  assert.ok(scripts.length > 0, 'no .ps1 files found');
  const all: BadInvocation[] = [];
  for (const file of scripts) {
    const text = readFileSync(file, 'utf8');
    for (const bad of findBadJoinPathInvocations(text)) {
      all.push({ line: bad.line, snippet: `${file.slice(ROOT.length + 1)}:${bad.line}: ${bad.snippet}` });
    }
  }
  assert.deepEqual(all, [], `Join-Path invocations missing a parameter (interactive ChildPath hang class):\n${all.map((b) => b.snippet).join('\n')}`);
});
