// The Claude Code guard that stops a commit or push from skipping the hooks. The commands are only read, never run.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const guard = join(dirname(fileURLToPath(import.meta.url)), '..', '.claude', 'hooks', 'commit-guard.mjs');

const repo = mkdtempSync(join(tmpdir(), 'guard-'));
spawnSync('git', ['init', '-q', repo]);
spawnSync('git', ['-C', repo, 'config', 'core.hooksPath', '.githooks']);
test.after(() => rmSync(repo, { recursive: true, force: true }));

const blocked = (command) => spawnSync(process.execPath, [guard], {
  input: JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: repo }),
  cwd: repo,
  env: { ...process.env, CLAUDE_PROJECT_DIR: repo },
}).status !== 0;

test('skipping or moving the hooks is blocked', () => {
  for (const c of [
    'git commit -m x --no-verify',
    'git commit -nm x',
    'git push --no-verify',
    'git push origin main --no-verify',
    'git config core.hooksPath /tmp',
    'git commit -m x \\\n  --no-verify',
    'git push `\n  --no-verify',
    'bash -c "git commit --no-verify -m x"',
    "pwsh -Command 'git push --no-verify'",
  ]) assert.ok(blocked(c), c);
});

test('ordinary commits, pushes and dry runs are not', () => {
  for (const c of ['git commit -m x', 'git push -n', 'git push origin main', 'git status', 'git commit -m "explain --no-verify"', 'bash -c "git status"']) assert.ok(!blocked(c), c);
});
