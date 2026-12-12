/**
 * P0-1 - PowerShell wrapper argument construction for successor
 * transactions (scripts/Prepare-AetherPhase5Runtimes.ps1).
 *
 * The independent review reproduced a parameter collision: the successor
 * `$updateArgs` bound `--expected-proposal-digest` to `$ProposalDigest`
 * while ApprovePackageUpdate bound `--proposal-digest` to the SAME variable
 * for the NEW successor proposal - two different immutable artifacts, and
 * the documented approval command could satisfy neither consistently.
 *
 * Two layers of evidence:
 *
 *  1. STRUCTURAL binding verification (executed everywhere): the wrapper
 *     source is parsed and every digest flag is checked per mode
 *     (stage/apply/verify/approve/recover) for its exact parameter binding,
 *     the collision is proven absent, and the first-update behaviour is
 *     preserved verbatim.
 *
 *  2. REAL ENGINE execution (executed wherever a PowerShell host exists):
 *     the actual wrapper runs end-to-end under pwsh/Windows PowerShell with
 *     a stub interpreter that records the argv it receives, and each mode's
 *     constructed arguments are asserted.  Where no PowerShell host exists
 *     this layer is reported as skipped-native (never silently passed).
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const WRAPPER = join(ROOT, 'scripts', 'Prepare-AetherPhase5Runtimes.ps1');
const source = readFileSync(WRAPPER, 'utf8');

function region(startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.ok(start >= 0, `marker not found: ${startMarker}`);
  const end = source.indexOf(endMarker, start);
  assert.ok(end > start, `end marker not found: ${endMarker}`);
  return source.slice(start, end);
}

// ---------------------------------------------------------------------------
// Layer 1 - structural argument-binding verification (executed)
// ---------------------------------------------------------------------------

test('P0-1 structural: distinct digest parameters are declared', () => {
  const params = region('param(', '\n)');
  for (const name of [
    'Transaction',
    'ExpectedApprovedDigest',
    'ExpectedBaselineProposalDigest',
    'ProposalDigest',
    'ExpectedStagedDigest',
    'ExpectedSourceCommit',
  ]) {
    assert.ok(params.includes(`$${name}`), `parameter declared: ${name}`);
  }
});

test('P0-1 structural: the successor $updateArgs binds --expected-proposal-digest to the BASELINE parameter only', () => {
  const successor = region("if ($Transaction -ne '') {", '}\n}');
  assert.ok(
    successor.includes("'--expected-proposal-digest', $ExpectedBaselineProposalDigest.ToLowerInvariant()"),
    'successor --expected-proposal-digest binds -ExpectedBaselineProposalDigest (the PRECEDING baseline proposal)',
  );
  assert.ok(
    successor.includes("'--expected-approved-digest', $ExpectedApprovedDigest.ToLowerInvariant()"),
    'successor --expected-approved-digest binds -ExpectedApprovedDigest',
  );
  assert.ok(successor.includes("'--transaction', $Transaction"), 'the transaction identity is passed');
  assert.ok(
    !successor.includes('$ProposalDigest'),
    'the successor baseline construction never references -ProposalDigest (the NEW proposal digest)',
  );
  assert.ok(
    successor.includes("Refuse 'a successor transaction requires -ExpectedBaselineProposalDigest"),
    'the missing-baseline-digest refusal is explicit',
  );
});

test('P0-1 structural: the collision is absent wrapper-wide and first-update behaviour is preserved', () => {
  assert.ok(
    !source.includes("'--expected-proposal-digest', $ProposalDigest"),
    'P0-1 collision: --expected-proposal-digest is never bound to $ProposalDigest',
  );
  // First-update (no -Transaction) construction is byte-preserved.
  assert.ok(
    source.includes("'--expected-proposal-digest', $ORIGINAL_PROPOSAL_SHA256,"),
    'first-update --expected-proposal-digest stays bound to the original proposal constant',
  );
  const firstUpdate = region('    $updateArgs = @(\n        ', '    if ($Transaction');
  assert.ok(!firstUpdate.includes("'--transaction'"), 'first-update args carry no transaction identity');
});

test('P0-1 structural: every update mode constructs the reviewed arguments (stage/apply/verify/approve/recover)', () => {
  const stage = region("if ($Mode -eq 'StagePackageUpdate') {", "if ($Mode -eq 'ApplyPackageUpdate') {");
  assert.ok(stage.includes("@('preflight-package-update') + $updateArgs"), 'stage preflight uses $updateArgs');
  assert.ok(stage.includes("@('stage-package-update') + $updateArgs"), 'stage uses $updateArgs');
  assert.ok(stage.includes("'--expected-source-commit'"), 'stage binds the reviewed source commit');
  assert.ok(stage.includes("'--wheel', $wheels[0].FullName"), 'stage binds the built wheel');
  assert.ok(!stage.includes("'--proposal-digest'"), 'stage never passes --proposal-digest');

  const apply = region("if ($Mode -eq 'ApplyPackageUpdate') {", "if ($Mode -eq 'VerifyPackageUpdate') {");
  assert.ok(apply.includes("@('apply-package-update') + $updateArgs"), 'apply uses $updateArgs');
  assert.ok(apply.includes("'--expected-staged-digest'"), 'apply binds the staged record digest');
  assert.ok(apply.includes("'--out-revised', $revisedProposal"), 'apply writes the NEW proposal at its mode-specific path');
  assert.ok(!apply.includes("'--proposal-digest'"), 'apply never passes --proposal-digest');

  const verify = region("if ($Mode -eq 'VerifyPackageUpdate') {", "if ($Mode -eq 'ApprovePackageUpdate') {");
  assert.ok(verify.includes("@('verify-package-update') + $updateArgs"), 'verify uses $updateArgs');
  assert.ok(verify.includes("'--expected-staged-digest'"), 'verify binds the staged record digest');
  assert.ok(verify.includes("'--revised-inventory', $revisedProposal"), 'verify reads the NEW proposal');
  assert.ok(!verify.includes("'--proposal-digest'"), 'verify never passes --proposal-digest');

  const approve = region("if ($Mode -eq 'ApprovePackageUpdate') {", "if ($Mode -eq 'RecoverPackageUpdate') {");
  assert.ok(approve.includes("@('approve-package-update') + $updateArgs"), 'approve uses $updateArgs (baseline binding)');
  assert.ok(
    approve.includes("'--proposal-digest', $ProposalDigest.ToLowerInvariant()"),
    'approve binds --proposal-digest to -ProposalDigest: the NEW successor proposal digest',
  );
  assert.ok(
    approve.includes("'--out', $revisedApproved"),
    'approve writes the approval at its mode-specific path (never over prior evidence)',
  );
  assert.ok(approve.includes("'--proof-record', $proofRecord"), 'approve consumes the corrected-module proof record');
  // The two digests coexist in the same call from DIFFERENT sources.
  assert.ok(
    approve.includes('+ $updateArgs') && approve.includes("'--proposal-digest', $ProposalDigest"),
    'approve carries both the baseline binding ($updateArgs) and the NEW proposal digest, from distinct parameters',
  );

  const recover = region("if ($Mode -eq 'RecoverPackageUpdate') {", '# ============================ Prepare');
  assert.ok(recover.includes("@('recover-package-update') + $updateArgs"), 'recover uses $updateArgs');
  assert.ok(!recover.includes("'--proposal-digest'"), 'recover never passes --proposal-digest');
});

// ---------------------------------------------------------------------------
// Layer 2 - real engine execution (pwsh / Windows PowerShell + stub argv log)
// ---------------------------------------------------------------------------

function findPowerShell(): string | null {
  const override = process.env.AETHER_TEST_POWERSHELL;
  if (override) return override;
  for (const candidate of ['pwsh', 'powershell']) {
    const probe = spawnSync(candidate, ['-NoProfile', '-NonInteractive', '-Command', '1'], {
      stdio: 'ignore',
    });
    if (probe.status === 0) return candidate;
  }
  return null;
}

/** POSIX stub interpreter script (shared with the executed stub test). */
function posixStubScript(): string {
  return [
    '#!/bin/sh',
    'if [ -n "$AETHER_TEST_ARGV_LOG" ]; then',
    '  echo --CALL-- >> "$AETHER_TEST_ARGV_LOG"',
    '  for a in "$@"; do echo "$a" >> "$AETHER_TEST_ARGV_LOG"; done',
    'fi',
    'for a in "$@"; do',
    '  if [ "$a" = "--version" ]; then echo "Python 3.12.10"; exit 0; fi',
    'done',
    'prev=""',
    'for a in "$@"; do',
    '  if [ "$prev" = "--wheel-dir" ]; then echo stub > "$a/stub-0.1-py3-none-any.whl"; fi',
    '  prev="$a"',
    'done',
    'exit 0',
  ].join('\n') + '\n';
}

/** Parse the stub argv log: --CALL-- separated groups, one arg per line. */
function parseStubLog(logText: string): string[][] {
  const calls: string[][] = [];
  for (const chunk of logText.split('--CALL--')) {
    const args = chunk.split('\n').map((l) => l.trim()).filter((l) => l.length > 0);
    if (args.length > 0) calls.push(args);
  }
  return calls;
}

const shell = findPowerShell();
const engineSkip =
  shell === null
    ? "native-unexecuted: no PowerShell host (pwsh/Windows PowerShell) in this environment; executes on the owner's Windows machine and any pwsh host"
    : false;

test('stub interpreter behaviour is exactly what the engine layer asserts (executed)', (t) => {
  if (process.platform === 'win32') {
    t.skip('POSIX stub variant; the Windows variant compiles with the inbox C# compiler');
    return;
  }
  const work = mkdtempSync(join(tmpdir(), 'aether-stub-'));
  try {
    const stub = join(work, 'python.exe');
    const log = join(work, 'argv.log');
    writeFileSync(stub, posixStubScript());
    chmodSync(stub, 0o755);
    const env = { ...process.env, AETHER_TEST_ARGV_LOG: log };
    const version = spawnSync(stub, ['--version'], { encoding: 'utf8', env });
    assert.equal(version.stdout.trim(), 'Python 3.12.10');
    const wheelDir = join(work, 'wheeldir');
    mkdirSync(wheelDir);
    const core = spawnSync(
      stub,
      ['stage-package-update', '--expected-proposal-digest', 'a'.repeat(64), '--wheel-dir', wheelDir],
      { encoding: 'utf8', env },
    );
    assert.equal(core.status, 0);
    const calls = parseStubLog(readFileSync(log, 'utf8'));
    assert.deepEqual(calls[0], ['--version']);
    assert.deepEqual(calls[1], [
      'stage-package-update',
      '--expected-proposal-digest',
      'a'.repeat(64),
      '--wheel-dir',
      wheelDir,
    ]);
    assert.ok(
      readFileSync(join(wheelDir, 'stub-0.1-py3-none-any.whl'), 'utf8').includes('stub'),
      'the stub synthesizes the staged wheel the wrapper looks for',
    );
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
});

test(
  'P0-1 engine: the actual wrapper passes distinct baseline/successor digests per mode (stage/apply/verify/approve/recover)',
  { skip: engineSkip },
  () => {
    const ps = shell as string;
    const work = mkdtempSync(join(tmpdir(), 'aether-wrapper-args-'));
    try {
      const runtime = join(work, 'runtime');
      const argvLog = join(work, 'argv.log');
      const venvPython = join(runtime, 'py312', 'Scripts', 'python.exe');
      mkdirSync(join(runtime, 'py312', 'Scripts'), { recursive: true });
      mkdirSync(join(runtime, 'py312', 'Lib', 'site-packages'), { recursive: true });
      mkdirSync(join(runtime, 'manifests'), { recursive: true });

      // Stub interpreter: records every call's argv (separated by --CALL--)
      // and synthesizes the outputs the wrapper consumes.  POSIX hosts use a
      // shell stub; Windows compiles a console stub with the inbox C#
      // compiler (no elevation, no network).
      if (process.platform !== 'win32') {
        writeFileSync(venvPython, posixStubScript());
        chmodSync(venvPython, 0o755);
      }

      const driver = join(work, 'driver.ps1');
      const cstub = [
        'using System; using System.IO;',
        'public class AeStub { public static void Main(string[] args) {',
        '  var log = Environment.GetEnvironmentVariable("AETHER_TEST_ARGV_LOG");',
        '  if (log != null) { using (var w = File.AppendText(log)) { w.WriteLine("--CALL--"); foreach (var a in args) w.WriteLine(a); } }',
        '  foreach (var a in args) if (a == "--version") { Console.WriteLine("Python 3.12.10"); return; }',
        '  for (int i = 0; i + 1 < args.Length; i++) if (args[i] == "--wheel-dir") File.WriteAllText(Path.Combine(args[i+1], "stub-0.1-py3-none-any.whl"), "stub");',
        '} }',
      ].join('\n');
      writeFileSync(
        driver,
        [
          `$ErrorActionPreference = 'Stop'`,
          `$ps = '${ps.replace(/'/g, "''")}'`,
          `$work = '${work.replace(/'/g, "''")}'`,
          `$runtime = Join-Path $work 'runtime'`,
          `$argvLog = Join-Path $work 'argv.log'`,
          `$env:AETHER_TEST_ARGV_LOG = $argvLog`,
          `$venvPython = Join-Path (Join-Path (Join-Path $runtime 'py312') 'Scripts') 'python.exe'`,
          `if ($env:OS -eq 'Windows_NT') {`,
          `  Add-Type -TypeDefinition @'`,
          cstub,
          `'@ -OutputAssembly $venvPython -OutputType ConsoleApplication`,
          `}`,
          `$wrapper = '${WRAPPER.replace(/'/g, "''")}'`,
          `function Invoke-Mode([string[]]$Arguments) {`,
          `  & $ps -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $wrapper @Arguments`,
          `}`,
          `$baselineDigest = 'a'.PadLeft(64, 'a')`,
          `$approvedDigest = 'b'.PadLeft(64, 'b')`,
          `$newDigest = 'c'.PadLeft(64, 'c')`,
          `$stagedDigest = 'd'.PadLeft(64, 'd')`,
          `$commit = 'e'.PadLeft(40, 'e')`,
          `$txn = Join-Path (Join-Path (Join-Path (Join-Path $runtime 'package-update') 'transactions') 'p5b-test')`,
          `New-Item -ItemType Directory -Path (Join-Path $txn 'wheel') -Force | Out-Null`,
          `Set-Content -LiteralPath (Join-Path $txn 'staged-record.json') -Value 'stub'`,
          `Set-Content -LiteralPath (Join-Path $txn 'inventory.proposed.json') -Value '{}'`,
          `Set-Content -LiteralPath (Join-Path $txn 'inventory.approved.json') -Value '{}'`,
          `New-Item -ItemType Directory -Path (Join-Path $runtime 'package-update') -Force | Out-Null`,
          `Set-Content -LiteralPath (Join-Path (Join-Path $runtime 'package-update') 'staged-record.json') -Value 'stub'`,
          `Write-Host '===STAGE==='`,
          `Invoke-Mode @('-Mode','StagePackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-test','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-ExpectedSourceCommit',$commit)`,
          `Write-Host '===APPLY==='`,
          `Invoke-Mode @('-Mode','ApplyPackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-test','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-ExpectedStagedDigest',$stagedDigest)`,
          `Write-Host '===VERIFY==='`,
          `Invoke-Mode @('-Mode','VerifyPackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-test','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-ExpectedStagedDigest',$stagedDigest)`,
          `Write-Host '===APPROVE==='`,
          `Invoke-Mode @('-Mode','ApprovePackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-test','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-ProposalDigest',$newDigest,'-ExpectedStagedDigest',$stagedDigest)`,
          `Write-Host '===RECOVER==='`,
          `Invoke-Mode @('-Mode','RecoverPackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-test','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest)`,
          `Write-Host '===FIRSTUPDATE==='`,
          `Invoke-Mode @('-Mode','StagePackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-ExpectedSourceCommit',$commit)`,
        ].join('\n'),
      );

      const run = spawnSync(ps, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', driver], {
        encoding: 'utf8',
        env: { ...process.env },
        timeout: 180_000,
      });
      const output = `${run.stdout}\n${run.stderr}`;
      // The stub log is grouped per call: --CALL-- followed by one arg per line.
      const logText = (() => {
        try {
          return readFileSync(join(work, 'argv.log'), 'utf8');
        } catch {
          return '';
        }
      })();
      const calls = parseStubLog(logText);
      // All six mode sections must have run (sequential markers in output).
      const sectionOf: string[] = [];
      for (const line of output.split('\n')) {
        const header = line.match(/^===([A-Z]+)===$/);
        if (header) sectionOf.push(header[1]);
      }
      assert.equal(sectionOf.length, 6, `all six mode sections ran (${output})`);
      const find = (subcommand: string, nth = 0): string[] => {
        const matches = calls.filter((args) => args.includes(subcommand));
        assert.ok(matches[nth], `stub captured ${subcommand} call #${nth + 1} (${output})`);
        return matches[nth];
      };
      const valueOf = (args: string[], flag: string): string => {
        const i = args.indexOf(flag);
        assert.ok(i >= 0 && i + 1 < args.length, `flag present with a value: ${flag}`);
        return args[i + 1];
      };

      // STAGE (successor): baseline digest + transaction bindings; no
      // --proposal-digest.  The first captured stage call is the successor
      // one (the first-update call runs last).
      const stageCore = find('stage-package-update');
      assert.equal(valueOf(stageCore, '--expected-proposal-digest'), 'a'.repeat(64));
      assert.equal(valueOf(stageCore, '--expected-approved-digest'), 'b'.repeat(64));
      assert.equal(valueOf(stageCore, '--transaction'), 'p5b-test');
      assert.ok(!stageCore.includes('--proposal-digest'), 'stage never receives --proposal-digest');

      // APPLY / VERIFY: same baseline binding.
      for (const subcommand of ['apply-package-update', 'verify-package-update']) {
        const core = find(subcommand);
        assert.equal(valueOf(core, '--expected-proposal-digest'), 'a'.repeat(64));
        assert.ok(!core.includes('--proposal-digest'), `${subcommand} never receives --proposal-digest`);
      }

      // APPROVE: BOTH digests from distinct parameters with distinct values.
      const approveCore = find('approve-package-update');
      assert.equal(valueOf(approveCore, '--expected-proposal-digest'), 'a'.repeat(64));
      assert.equal(valueOf(approveCore, '--proposal-digest'), 'c'.repeat(64));
      assert.notEqual(
        valueOf(approveCore, '--expected-proposal-digest'),
        valueOf(approveCore, '--proposal-digest'),
        'baseline and successor proposal digests are distinct artifacts',
      );
      assert.ok(approveCore.includes('--out'), 'approve writes the new approval');
      assert.ok(approveCore.includes('--proof-record'), 'approve consumes the proof record');

      // RECOVER: baseline binding only.
      const recoverCore = find('recover-package-update');
      assert.equal(valueOf(recoverCore, '--expected-proposal-digest'), 'a'.repeat(64));
      assert.ok(!recoverCore.includes('--proposal-digest'));

      // FIRST-UPDATE preservation: original proposal constant, no transaction.
      const firstCore = find('stage-package-update', 1);
      assert.equal(
        valueOf(firstCore, '--expected-proposal-digest'),
        '68d23f0f721ade87b76986196dc6490349963d6f668b5f6898dc5e17235da0d2',
        'first update keeps the original approved proposal binding',
      );
      assert.ok(!firstCore.includes('--transaction'), 'first update keeps its non-transaction behaviour');
    } finally {
      rmSync(work, { recursive: true, force: true });
    }
  },
);

// ---------------------------------------------------------------------------
// P5-N05 - subsequent successor deployment baseline (structural, executed)
// ---------------------------------------------------------------------------

test('P5-N05 structural: explicit preceding baseline inventory parameters are declared', () => {
  const params = region('param(', '\n)');
  for (const name of ['BaselineProposalInventory', 'BaselineApprovedInventory']) {
    assert.ok(params.includes(`$${name}`), `parameter declared: ${name}`);
  }
  assert.ok(
    params.includes('[string]$BaselineProposalInventory') &&
      params.includes('[string]$BaselineApprovedInventory'),
    'both baseline inventory paths are string parameters',
  );
});

test('P5-N05 structural: the baseline pair binds --proposed-inventory/--approved-inventory exactly, both-or-neither', () => {
  const successor = region("if ($Transaction -ne '') {", '}\n}');
  assert.ok(
    successor.includes("if (($BaselineProposalInventory -eq '') -xor ($BaselineApprovedInventory -eq '')) {"),
    'an incomplete baseline pair (exactly one path) is refused',
  );
  assert.ok(
    successor.includes("Refuse 'specify BOTH -BaselineProposalInventory and -BaselineApprovedInventory"),
    'the incomplete-pair refusal names both parameters',
  );
  assert.ok(
    successor.includes("$baselineProposal = (Resolve-Path -LiteralPath $BaselineProposalInventory).Path"),
    'the explicit proposal path is resolved and existence-checked',
  );
  assert.ok(
    successor.includes("$baselineApproved = (Resolve-Path -LiteralPath $BaselineApprovedInventory).Path"),
    'the explicit approved path is resolved and existence-checked',
  );
  assert.ok(
    successor.includes("'--proposed-inventory', $baselineProposal"),
    'the core receives --proposed-inventory bound to the EXPLICIT baseline proposal path',
  );
  assert.ok(
    successor.includes("'--approved-inventory', $baselineApproved"),
    'the core receives --approved-inventory bound to the EXPLICIT baseline approved path',
  );
  // The pair travels inside the shared $updateArgs construction, so EVERY
  // mode (preflight/stage/apply/verify/approve/recover) sees it.  The
  // successor's $updateArgs is built inside the successor branch; all modes
  // concatenate $updateArgs (covered by the P0-1 mode test).
  const successorArgs = successor.slice(successor.indexOf('$updateArgs = @('));
  assert.ok(
    successorArgs.includes("'--proposed-inventory', $baselineProposal") &&
      successorArgs.includes("'--approved-inventory', $baselineApproved"),
    'the baseline pair is part of $updateArgs for every update mode',
  );
});

test('P5-N05 structural: manifests fallback is first-successor-only and no approval is ever copied over earlier manifests', () => {
  const successor = region("if ($Transaction -ne '') {", '}\n}');
  assert.ok(
    successor.includes("$baselineProposal = Join-Path $manifestDir 'inventory.revised.proposed.json'") &&
      successor.includes("$baselineApproved = Join-Path $manifestDir 'inventory.revised.json'"),
    'the fallback pair names the EXISTING first-update manifests (no new names, no copies)',
  );
  assert.ok(
    successor.includes('fallback pair covers only the first') &&
      successor.includes("$BaselineProposalInventory -ne ''"),
    'the fallback is explicitly first-successor-only; subsequent transactions bind the previous transaction outputs',
  );
  // Preservation: the wrapper writes approvals only at the transaction
  // namespace; nothing writes inventory.approved.json into manifests.
  const approve = region("if ($Mode -eq 'ApprovePackageUpdate') {", "if ($Mode -eq 'RecoverPackageUpdate') {");
  assert.ok(
    approve.includes("'--out', $revisedApproved") && !approve.includes("$manifestDir"),
    'approve writes the new approval at its transaction path, never into manifests/',
  );
});

// ---------------------------------------------------------------------------
// P5-N05 - real engine execution of the explicit-baseline pair (native)
// ---------------------------------------------------------------------------

test(
  'P5-N05 engine: the actual wrapper passes the EXPLICIT baseline pair on every update mode and refuses an incomplete pair',
  { skip: engineSkip },
  () => {
    const ps = shell as string;
    const work = mkdtempSync(join(tmpdir(), 'aether-wrapper-p5n05-'));
    try {
      const runtime = join(work, 'runtime');
      const argvLog = join(work, 'argv.log');
      const venvPython = join(runtime, 'py312', 'Scripts', 'python.exe');
      mkdirSync(join(runtime, 'py312', 'Scripts'), { recursive: true });
      mkdirSync(join(runtime, 'py312', 'Lib', 'site-packages'), { recursive: true });
      mkdirSync(join(runtime, 'manifests'), { recursive: true });
      if (process.platform !== 'win32') {
        writeFileSync(venvPython, posixStubScript());
        chmodSync(venvPython, 0o755);
      }
      // A previous successor namespace: the explicitly bound baseline pair.
      const baselineDir = join(runtime, 'package-update', 'transactions', 'p5b-2026-12-10-prev');
      mkdirSync(baselineDir, { recursive: true });
      writeFileSync(join(baselineDir, 'inventory.proposed.json'), '{}');
      writeFileSync(join(baselineDir, 'inventory.approved.json'), '{}');
      const txn = join(runtime, 'package-update', 'transactions', 'p5b-next');
      mkdirSync(join(txn, 'wheel'), { recursive: true });
      writeFileSync(join(txn, 'staged-record.json'), 'stub');
      writeFileSync(join(txn, 'inventory.proposed.json'), '{}');
      writeFileSync(join(txn, 'inventory.approved.json'), '{}');

      const driver = join(work, 'driver.ps1');
      writeFileSync(
        driver,
        [
          `$ErrorActionPreference = 'Stop'`,
          `$wrapper = '${WRAPPER.replace(/'/g, "''")}'`,
          `$runtime = '${runtime.replace(/'/g, "''")}'`,
          `$venvPython = '${venvPython.replace(/'/g, "''")}'`,
          `$argvLog = '${argvLog.replace(/'/g, "''")}'`,
          `$env:AETHER_TEST_ARGV_LOG = $argvLog`,
          `$baselineProposal = '${join(baselineDir, 'inventory.proposed.json').replace(/'/g, "''")}'`,
          `$baselineApproved = '${join(baselineDir, 'inventory.approved.json').replace(/'/g, "''")}'`,
          `$baselineDigest = 'a'.PadLeft(64, 'a')`,
          `$approvedDigest = 'b'.PadLeft(64, 'b')`,
          `$newDigest = 'c'.PadLeft(64, 'c')`,
          `$stagedDigest = 'd'.PadLeft(64, 'd')`,
          `$commit = 'e'.PadLeft(40, 'e')`,
          `function Invoke-Mode([string[]]$Arguments) {`,
          `  & $ps -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $wrapper @Arguments`,
          `}`,
          `Write-Host '===STAGE==='`,
          `Invoke-Mode @('-Mode','StagePackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-next','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-BaselineProposalInventory',$baselineProposal,'-BaselineApprovedInventory',$baselineApproved,'-ExpectedSourceCommit',$commit)`,
          `Write-Host '===APPLY==='`,
          `Invoke-Mode @('-Mode','ApplyPackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-next','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-BaselineProposalInventory',$baselineProposal,'-BaselineApprovedInventory',$baselineApproved,'-ExpectedStagedDigest',$stagedDigest)`,
          `Write-Host '===RECOVER==='`,
          `Invoke-Mode @('-Mode','RecoverPackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-next','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-BaselineProposalInventory',$baselineProposal,'-BaselineApprovedInventory',$baselineApproved)`,
          `Write-Host '===MIXEDPAIR==='`,
          `try {`,
          `  Invoke-Mode @('-Mode','StagePackageUpdate','-PythonExe',$venvPython,'-RuntimeRoot',$runtime,'-Transaction','p5b-mixed','-ExpectedApprovedDigest',$approvedDigest,'-ExpectedBaselineProposalDigest',$baselineDigest,'-BaselineProposalInventory',$baselineProposal,'-ExpectedSourceCommit',$commit)`,
          `  Write-Host 'MIXED-ACCEPTED'`,
          `} catch {`,
          `  Write-Host ('MIXED-REFUSED:' + $_.Exception.Message)`,
          `}`,
        ].join('\n'),
      );
      const run = spawnSync(ps, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', driver], {
        encoding: 'utf8',
        env: { ...process.env },
        timeout: 180_000,
      });
      const output = `${run.stdout}\n${run.stderr}`;
      assert.ok(!output.includes('MIXED-ACCEPTED'), `an incomplete baseline pair must refuse (${output})`);
      assert.ok(output.includes('MIXED-REFUSED') || output.includes('requires BOTH'), `the refusal is explicit (${output})`);
      const calls = parseStubLog(readFileSync(argvLog, 'utf8'));
      for (const subcommand of ['stage-package-update', 'apply-package-update', 'recover-package-update']) {
        const call = calls.find((args) => args.includes(subcommand));
        assert.ok(call, `${subcommand} ran under the explicit baseline pair (${output})`);
        const pair = call as string[];
        assert.equal(pair[pair.indexOf('--proposed-inventory') + 1], join(baselineDir, 'inventory.proposed.json'));
        assert.equal(pair[pair.indexOf('--approved-inventory') + 1], join(baselineDir, 'inventory.approved.json'));
        assert.equal(pair[pair.indexOf('--expected-approved-digest') + 1], 'b'.repeat(64));
        assert.equal(pair[pair.indexOf('--expected-proposal-digest') + 1], 'a'.repeat(64));
      }
    } finally {
      rmSync(work, { recursive: true, force: true });
    }
  },
);
