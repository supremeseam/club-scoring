// Limits the shell for the read-only reviewer agent to tests and read-only git.
// Used by the PreToolUse hook in .claude/agents/reviewer.md. Anything not listed here is refused.
// Changing this list changes what the reviewer can do, so review it like a permission change.
import { readFileSync } from 'node:fs';

// Exact commands.
const COMMANDS = new Set([
  'npm test',
  'npm run test:py',
  'npm run test:py:fast',
  'npm run lint',
  'npm run test:web',
  'npm --prefix frontend run typecheck',
  'npm --prefix frontend run test',
  'npm --prefix frontend audit --omit=dev --audit-level=high',
]);
// One test file or test name at a time.
const PATTERNS = [
  /^npm run test:py -- -k \w+$/,
  /^node --test \.githooks\/[\w-]+\.test\.mjs$/,
];
const GIT = new Set(['status', 'diff', 'log', 'show', 'blame', 'ls-files', 'merge-base', 'rev-parse']);

function gitAllowed(words) {
  if (words.join(' ') === 'git branch --show-current') return true;
  if (words[0] !== 'git' || !GIT.has(words[1])) return false;
  return words.slice(2).every((w) =>
    // Options that write a file, run another program, or read outside the repository (git accepts shortened names).
    !/^--(ou|e|te|no-i|cont)/.test(w) &&
    // Paths outside the repository: absolute, home, drive letter, backslash, or a ".." folder.
    !/^[/~]|^[A-Za-z]:|\\|(^|\/)\.\.(\/|$)/.test(w));
}

function allowed(command) {
  const c = command.trim();
  // No chaining, redirects, substitution, variables, globs, comments or quotes: one plain command only.
  if (!/^[\w \-./:=@^~,+%]+$/.test(c)) return false;
  return COMMANDS.has(c) || PATTERNS.some((p) => p.test(c)) || gitAllowed(c.split(/ +/));
}

let decision = 'deny';
try {
  const { tool_input } = JSON.parse(readFileSync(0, 'utf8'));
  if (allowed(tool_input.command) && !tool_input.run_in_background) decision = 'allow';
} catch { /* unreadable input stays denied */ }

console.log(JSON.stringify({
  hookSpecificOutput: {
    hookEventName: 'PreToolUse',
    permissionDecision: decision,
    permissionDecisionReason: decision === 'allow'
      ? 'Test or read-only git command.'
      : 'The reviewer is read-only. Run one plain command from the list in .claude/hooks/readonly-guard.mjs (tests, read-only git), or use Read, Grep and Glob. Do not look for a way around this.',
  },
}));
