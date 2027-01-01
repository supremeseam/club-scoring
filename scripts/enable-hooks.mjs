// Turns on the checks in .githooks for this clone. Runs on every install, so nobody has to remember it.
// It does nothing in CI or in a copy without git, such as the hosted build.
import { execFileSync } from 'node:child_process';
import { chmodSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();

if (!process.env.CI && existsSync(new URL('../.git', import.meta.url)) && existsSync(new URL('../.githooks', import.meta.url))) {
  // Mac and Linux skip a hook that is not marked executable, and Windows does not record the mark.
  for (const h of ['pre-commit', 'pre-push']) chmodSync(new URL(`../.githooks/${h}`, import.meta.url), 0o755);
  let now = '';
  try { now = git('config', '--get', 'core.hooksPath'); } catch { /* not set */ }
  try {
    if (!now) git('config', 'core.hooksPath', '.githooks');
    else if (now !== '.githooks') console.warn(`Git hooks: this clone uses ${now}, so the checks in .githooks are off. To turn them on: git config core.hooksPath .githooks`);
  } catch { console.warn('Git hooks: could not turn on the checks in .githooks. Run: git config core.hooksPath .githooks'); }
}
