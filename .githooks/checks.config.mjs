// What the git hooks run in this repository. The other files in .githooks are shared with another repository.
import { existsSync } from 'node:fs';
import { which } from './lib.mjs';

const node = process.execPath;
const python = which('python') || which('python3') || 'python';
const uv = (...args) => ({ cmd: python, args: ['-m', 'uv', ...args] });

/** Lint the staged copies, which are in dir. */
export function lint(files, dir) {
  const js = files.filter((f) => /^frontend\/(src|e2e)\/.*\.(ts|tsx|js|mjs)$/.test(f));
  const py = files.filter((f) => f.endsWith('.py'));
  const at = (list) => list.map((f) => `${dir}/${f}`);
  return [
    ...(js.length ? [{ name: 'lint web', cmd: node, args: ['frontend/node_modules/oxlint/bin/oxlint', '--quiet', '-c', 'frontend/.oxlintrc.json', ...at(js)] }] : []),
    ...(py.length ? [{ name: 'lint python', ...uv('tool', 'run', 'ruff@0.17.8', 'check', '--select', 'E9,F63,F7,F82', ...at(py)) }] : []),
  ];
}

// Which tests cover which part of the back end. Anything not listed runs the whole suite, about 20 seconds.
const COVERS = [
  [/^backend\/scoring\//, ['scoring', 'pursuit', 'pursuit_race', 'api']],
  [/^backend\/crew\//, ['cognito', 'crew', 'crew_alerts', 'crew_digest', 'crew_golive', 'crew_roster', 'crew_season', 'crew_series', 'roles']],
  [/^backend\/accounts\//, ['auth_hardening', 'cognito', 'member_boats', 'roles', 'api']],
];

export function tests(files) {
  const jobs = [];
  const backend = files.filter((f) => f.startsWith('backend/') && !f.endsWith('.md'));
  if (backend.length) {
    const chosen = new Set(['backend/tests/test_repo_hygiene.py']);
    let all = false;
    for (const f of backend) {
      const covers = COVERS.find(([p]) => p.test(f));
      if (/^backend\/tests\/test_\w+\.py$/.test(f)) { if (existsSync(f)) chosen.add(f); }
      else if (covers) covers[1].forEach((t) => chosen.add(`backend/tests/test_${t}.py`));
      else all = true;
    }
    jobs.push({ name: all ? 'all back-end tests' : 'related back-end tests', ...uv('run', '--project', 'backend', '--with', 'pytest-xdist', 'python', '-m', 'pytest', ...(all ? ['backend'] : chosen), '-q', '-n', '8') });
  }
  const web = files.filter((f) => /^frontend\/(src\/|package|tsconfig|vite)/.test(f));
  if (web.length) {
    jobs.push({ name: 'types', cmd: node, args: ['frontend/node_modules/typescript/bin/tsc', '--noEmit', '-p', 'frontend'] });
    jobs.push({ name: 'web tests', cmd: node, args: ['frontend/node_modules/vitest/vitest.mjs', 'run', '--root', 'frontend'] });
  }
  if (files.some((f) => f.startsWith('.githooks/'))) jobs.push({ name: 'hook tests', cmd: node, args: ['--test', '.githooks/*.test.mjs'] });
  return jobs;
}

/** Files written by tools. The AI review leaves them out. */
export const generated = ['**/package-lock.json', '**/uv.lock', '**/.terraform.lock.hcl', 'openapi.json', 'frontend/src/api/schema.d.ts'];
