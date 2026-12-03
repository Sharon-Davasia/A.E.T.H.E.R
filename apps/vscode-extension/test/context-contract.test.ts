import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import test from 'node:test';
import { makeWorkspaceContextWire } from '../src/evidenceContract';

const observation = {
  workspace_folders: ['file:///tmp/wp03-fixture'],
  active_editor_uri: 'file:///tmp/wp03-fixture/main.py',
  document_version: 7,
  dirty: false,
  line_ending: 'crlf' as const,
  encoding: 'utf-8-bom' as const,
  buffer_sha256: 'a'.repeat(64),
  disk_sha256: 'b'.repeat(64),
  source_text: 'print("synthetic")\n',
  source_truncated: false,
  selected_text: 'synthetic',
  selection_truncated: false,
  selection: { start_line: 0, start_character: 0, end_line: 0, end_character: 9, selected_text_sha256: 'c'.repeat(64) },
  diagnostics: [{ severity: 'warning' as const, message: 'fixture diagnostic', source: 'fixture', line: 1, code: 'W001' }],
  observed_at: '2026-12-03T00:00:00Z',
};

test('extension wire payload is strict and omits client workspace authority', async () => {
  const generated = makeWorkspaceContextWire(observation, 'd'.repeat(32), true, true);
  const expected = JSON.parse(await readFile(join(__dirname, '../../test/fixtures/context-wire.json'), 'utf8'));
  assert.deepEqual(generated, expected);
  assert.equal(Object.hasOwn(generated, 'workspace_id'), false);
  assert.throws(() => makeWorkspaceContextWire({ ...observation, workspace_id: 'forged' } as never, 'd'.repeat(32), true, true), /workspace_context_schema_invalid/);
});
