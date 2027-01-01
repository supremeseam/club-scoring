// Shared by the git hooks: running programs, and taking clean copies of what git has recorded.
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';

export const git = (args, opts = {}) => execFileSync('git', args, { encoding: 'utf8', maxBuffer: 1 << 29, ...opts });
export const names = (out) => out.split('\0').filter(Boolean);
export const root = () => git(['rev-parse', '--show-toplevel']).trim();

/** Git points hooks at its own index and folders. Programs a hook starts should find the repository for themselves. */
export function cleanEnv(extra = {}) {
  const env = { ...process.env, ...extra };
  for (const k of Object.keys(env)) if (/^GIT_(DIR|INDEX_FILE|WORK_TREE|PREFIX)$/.test(k)) delete env[k];
  return env;
}

/** Full path of a program, or ''. Also looks where command-line tools install themselves without changing PATH. */
export function which(name) {
  const ends = process.platform === 'win32' ? ['.exe', '.cmd', '.bat'] : [''];
  const dirs = [...(process.env.PATH ?? '').split(delimiter), join(homedir(), '.local', 'bin')];
  for (const dir of dirs) for (const end of ends) if (dir && existsSync(join(dir, name + end))) return join(dir, name + end);
  return '';
}

/** Runs a program to the end: { code, out, err }. Code 127 means it could not start, 124 that it ran out of time. */
export function run(cmd, args, { input = '', timeout = 120_000, cwd, env = cleanEnv(), shell = false } = {}) {
  return new Promise((done) => {
    // Windows runs .cmd files only through its shell. Arguments given to those must not need quoting.
    const viaShell = shell || /\.(cmd|bat)$/i.test(cmd);
    const child = spawn(viaShell && !shell ? `"${cmd}"` : cmd, args, { cwd, env, shell: viaShell, windowsHide: true });
    let out = '', err = '', late = false;
    const timer = setTimeout(() => {
      late = true;
      if (process.platform === 'win32') spawn('taskkill', ['/pid', String(child.pid), '/t', '/f'], { stdio: 'ignore' });
      else child.kill('SIGKILL');
    }, timeout);
    const finish = (code) => { clearTimeout(timer); done({ code: late ? 124 : code, out, err }); };
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d; });
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d; });
    child.on('error', (e) => { err += e.message; finish(127); });
    child.on('close', (code) => finish(code ?? 1));
    child.stdin.on('error', () => {});
    child.stdin.end(input);
  });
}

/** Calls fn with a temporary folder and removes the folder afterwards. */
export async function withTemp(fn) {
  const dir = mkdtempSync(join(tmpdir(), 'hook-')).replaceAll('\\', '/');
  try { return await fn(dir); } finally {
    try { rmSync(dir, { recursive: true, force: true, maxRetries: 5 }); } catch { /* left for the system to clear */ }
  }
}

/** Writes files as git has them, staged (tree = '') or in a commit, into dir. Never copies from the working folder. */
export function snapshot(dir, { tree = '', files, tmp }) {
  const env = { ...process.env };
  if (tree) {
    env.GIT_INDEX_FILE = `${tmp}/index-${Math.random().toString(36).slice(2)}`;
    git(['read-tree', tree], { env });
  }
  const have = new Set(names(git(['ls-files', '-z'], { env })));
  const wanted = files ? files.filter((f) => have.has(f)) : [...have];
  if (wanted.length) git(['checkout-index', '-f', `--prefix=${dir}/`, '-z', '--stdin'], { env, input: wanted.join('\0') + '\0' });
  return wanted;
}
