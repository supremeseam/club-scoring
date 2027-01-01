// Semgrep's OWASP Top Ten rules on changed files. Only problems the change adds count, so old ones don't block new work.
// The commit hook calls it for staged files. CI runs `node .githooks/semgrep.mjs --since <commit>`, where a scan that
// cannot run is a failure; on a person's computer it is a warning.
import { mkdirSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { cleanEnv, git, names, root, run, snapshot, which, withTemp } from './lib.mjs';

const VERSION = '1.190.0';
const ARGS = ['scan', '--config', 'p/owasp-top-ten', '--metrics', 'off', '--disable-version-check', '--quiet', '--json', '.'];

function command() {
  if (which('semgrep')) return [which('semgrep'), ARGS];
  if (which('uvx')) return [which('uvx'), [`semgrep@${VERSION}`, ...ARGS]];
  const python = which('python3') || which('python');
  return python ? [python, ['-m', 'uv', 'tool', 'run', `semgrep@${VERSION}`, ...ARGS]] : null;
}

/** { ran, why, findings: [text], notes: [text] } for files as they are in `tree` ('' = staged), compared with `before`. */
export async function scan({ files, tree = '', before }) {
  const cmd = command();
  if (!cmd) return { ran: false, why: 'Semgrep needs uv (https://docs.astral.sh/uv/)', findings: [], notes: [] };
  return withTemp(async (tmp) => {
    for (const d of ['old', 'new']) mkdirSync(`${tmp}/${d}`);
    if (!snapshot(`${tmp}/new`, { tree, files, tmp }).length) return { ran: true, findings: [], notes: [] };
    if (before) snapshot(`${tmp}/old`, { tree: before, files, tmp });
    const r = await run(cmd[0], cmd[1], { cwd: tmp, env: cleanEnv({ PYTHONUTF8: '1' }), timeout: 180_000 });
    let results;
    try { results = JSON.parse(r.out).results; } catch { /* handled below */ }
    if (r.code !== 0 || !results) {
      return { ran: false, why: `Semgrep did not finish (exit ${r.code}): ${(r.err || r.out).trim().split('\n').pop().slice(0, 300)}`, findings: [], notes: [] };
    }
    const text = new Map();
    const line = (path, n) => {
      if (!text.has(path)) text.set(path, readFileSync(`${tmp}/${path}`, 'utf8').split('\n'));
      return (text.get(path)[n - 1] ?? '').trim();
    };
    const old = new Map();
    const findings = [], notes = [];
    const all = results.map((f) => ({ ...f, path: f.path.replaceAll('\\', '/').replace(/^\.\//, '') }));
    const isOld = (f) => f.path.startsWith('old/');
    for (const x of [...all.filter(isOld), ...all.filter((f) => !isOld(f))]) {
      const path = x.path.slice(4);
      const key = `${x.check_id}|${path}|${line(x.path, x.start.line)}`;
      if (isOld(x)) { old.set(key, (old.get(key) ?? 0) + 1); continue; }
      if (old.get(key)) { old.set(key, old.get(key) - 1); continue; }
      const say = `${path}:${x.start.line}: ${x.check_id.split('.').pop()} (${x.extra.severity})\n    ${x.extra.message.replace(/\s+/g, ' ').slice(0, 300)}`;
      (['INFO', 'LOW'].includes(x.extra.severity) ? notes : findings).push(say);
    }
    return { ran: true, findings, notes };
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.chdir(root());
  const since = process.argv[process.argv.indexOf('--since') + 1];
  const base = git(['merge-base', since, 'HEAD']).trim();
  const files = names(git(['diff', '--name-only', '--no-renames', '--diff-filter=AM', '-z', base, 'HEAD']));
  const r = await scan({ files, tree: 'HEAD', before: base });
  for (const f of r.notes) console.log(`note: ${f}`);
  for (const f of r.findings) console.error(f);
  if (!r.ran) console.error(r.why);
  else console.log(`Semgrep: ${files.length} changed files, ${r.findings.length} new problems.`);
  process.exitCode = r.ran && !r.findings.length ? 0 : 1;
}
