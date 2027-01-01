// Runs before every commit, in parallel and without AI: secret scan, lint, tests for what changed, and Semgrep's OWASP
// rules. Lint and Semgrep read the staged version of each file; tests run on the working folder.
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { lint, tests } from './checks.config.mjs';
import { git, names, root, run, snapshot, withTemp } from './lib.mjs';
import { scan } from './semgrep.mjs';

process.chdir(root());
const files = names(git(['diff', '--cached', '--name-only', '--no-renames', '--diff-filter=AM', '-z']));
const touched = names(git(['diff', '--cached', '--name-only', '--no-renames', '-z']));
let head = '';
try { head = git(['rev-parse', '--verify', '-q', 'HEAD']).trim(); } catch { /* first commit */ }

const program = async ({ name, cmd, args }) => {
  const r = await run(cmd, args, { timeout: 300_000 });
  return { name, ok: r.code === 0, text: r.code ? `${r.out}\n${r.err}`.trim() : '' };
};
// The secret scan reads git's own index, so it keeps git's environment.
const secrets = async () => {
  const r = await run(process.execPath, [fileURLToPath(new URL('secret-scan.mjs', import.meta.url))], { env: process.env });
  return { name: 'secrets', ok: r.code === 0, text: r.err.trim() };
};
const semgrep = async () => {
  const r = await scan({ files, before: head });
  if (!r.ran) return { name: 'semgrep', ok: true, warn: `not run. ${r.why}. CI will run it.` };
  return { name: 'semgrep', ok: !r.findings.length, text: r.findings.join('\n'), warn: r.notes.join('\n') };
};
const timed = async (job) => {
  const start = Date.now();
  const r = await job;
  return { ...r, s: ((Date.now() - start) / 1000).toFixed(1) };
};

const results = await withTemp(async (tmp) => {
  const dir = `${tmp}/staged`;
  mkdirSync(dir);
  snapshot(dir, { files, tmp });
  return Promise.all([secrets(), ...lint(files, dir).map(program), ...tests(touched).map(program), ...(files.length ? [semgrep()] : [])].map(timed));
});
for (const r of results) {
  if (r.warn) console.error(`${r.name}: ${r.warn}`);
  if (!r.ok) console.error(`\n--- ${r.name} failed ---\n${r.text.split('\n').slice(-60).join('\n')}`);
}
console.error(`pre-commit: ${results.map((r) => `${r.name} ${r.ok ? (r.warn?.startsWith('not run') ? 'skipped' : 'ok') : 'FAILED'} ${r.s}s`).join(', ')}`);
if (results.some((r) => !r.ok)) {
  console.error('Commit refused. Fix the cause and commit again.');
  process.exitCode = 1;
}
