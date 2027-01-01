// Looks for secrets in what is about to be committed. Run by .githooks/pre-commit; exit code 1 refuses the commit.
// `node .githooks/secret-scan.mjs --all` checks every tracked file instead.
// It reports where a secret is and what kind, never the value.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const PRIVATE_FILES = [
  /(^|\/)\.env$/, /(^|\/)\.env\.(?!example$)[^/]+$/, /\.tfstate(\.|$)/, /\.tfvars$/, /\.tfplan$/,
  /\.(pem|key|p12|pfx)$/, /\.sqlite3?(-wal|-shm|-journal)?$/, /(^|\/)credentials(\.json)?$/, /(^|\/)id_(rsa|ed25519|ecdsa)$/,
];

const SECRETS = {
  'AWS access key': /\b(AKIA|ASIA)[0-9A-Z]{16}\b/,
  'private key': /-----BEGIN ([A-Z]+ )*PRIVATE KEY-----/,
  'GitHub token': /\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})/,
  'Slack token': /\bxox[baprs]-[A-Za-z0-9-]{10,}/,
  'Anthropic or OpenAI key': /\bsk-(ant-|proj-)?[A-Za-z0-9_-]{32,}/,
  'Google API key': /\bAIza[0-9A-Za-z_-]{35}/,
  'Stripe live key': /\b[sr]k_live_[0-9A-Za-z]{16,}/,
  'hard-coded secret': /\b[\w-]*(secret|password|passwd|token|api_?key|access_?key)[\w-]*["']?\s*[:=]\s*["'](?!dev-insecure)(?=[^"']*\d)(?=[^"']*[A-Za-z])[A-Za-z0-9+/_=-]{24,}["']/i,
  'hard-coded AWS secret': /\bAWS_SECRET_ACCESS_KEY\s*=\s*["']?[A-Za-z0-9+/]{40}/,
};
// Tests use made-up passwords and keys, so only the exact key formats above count there, not the two hard-coded ones.
const TEST = /(^|\/)tests?\//;
const GENERATED = /(^|\/)(package-lock\.json|uv\.lock|\.terraform\.lock\.hcl)$/;

export const privateFile = (path) => PRIVATE_FILES.some((p) => p.test(path));
export const secretIn = (line, path = '') => Object.keys(SECRETS).find((name) =>
  SECRETS[name].test(line) && !(name.startsWith('hard-coded') && TEST.test(path)));

const git = (...args) => execFileSync('git', args, { encoding: 'utf8', maxBuffer: 1 << 29 });
const names = (out) => out.split('\0').filter(Boolean);

/** Lines added by the staged change: [path, line number, text]. */
function* stagedLines() {
  let path = '', n = 0, header = true;
  for (const line of git('-c', 'core.quotePath=false', 'diff', '--cached', '-U0', '--no-color', '--no-ext-diff', '--no-renames').split('\n')) {
    if (line.startsWith('diff --git ')) header = true;
    else if (header && line.startsWith('+++ ')) path = line.slice(4).replace(/^b\//, '').trim();
    else if (line.startsWith('@@')) { header = false; n = Number(/\+(\d+)/.exec(line)[1]); }
    else if (!header && line.startsWith('+')) yield [path, n++, line.slice(1)];
  }
}

function* trackedLines() {
  for (const path of names(git('ls-files', '-z'))) {
    let text = '';
    try { text = readFileSync(path, 'utf8'); } catch { continue; }
    if (text.includes('\0')) continue;
    let n = 1;
    for (const line of text.split('\n')) yield [path, n++, line];
  }
}

function main() {
  process.chdir(git('rev-parse', '--show-toplevel').trim());
  const all = process.argv.includes('--all');
  // Only newly added files: one that is already tracked was let in on purpose. Its contents are still checked.
  const added = all ? [] : names(git('diff', '--cached', '--name-only', '--no-renames', '--diff-filter=A', '-z'));
  const found = added.filter(privateFile).map((f) => `${f}: private file`);
  for (const [path, n, text] of all ? trackedLines() : stagedLines()) {
    const kind = !GENERATED.test(path) && secretIn(text, path);
    if (kind) found.push(`${path}:${n}: ${kind}`);
  }
  if (!found.length) return;
  console.error(`Possible secrets${all ? '' : '; commit refused'}:\n  ${found.join('\n  ')}\n`
    + 'Take them out and commit again. If one was ever pushed, replace the key as well.\n'
    + 'If this is a false alarm, a person should decide, not an agent: fix the pattern in .githooks/secret-scan.mjs.');
  process.exitCode = 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
