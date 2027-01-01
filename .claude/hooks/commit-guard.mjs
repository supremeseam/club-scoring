// Stops Claude Code skipping the checks in .githooks when it commits or pushes. Runs before every shell command.
// The checks themselves are git hooks, so they cover every tool and every person. Other tools rely on the rule in AGENTS.md.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

const TURN_ON = 'git config core.hooksPath .githooks';

function problem(command) {
  // Ignore message text: heredocs, PowerShell here-strings, then quoted strings. A command quoted for another shell is kept.
  const c = command
    .replace(/[\\`]\r?\n/g, ' ') // a command continued on the next line
    .replace(/(\s-(?:[a-z]*c|command)\s+)(['"])([\s\S]*?)\2/gi, (s, flag, q, inner) => (/\b(?:ba|z)?sh\b|powershell|pwsh/i.test(command) ? `${flag}${inner}` : s))
    .replace(/<<-?\s*(['"]?)(\w+)\1[\s\S]*?\n\s*\2\b/g, ' ')
    .replace(/@(['"])\r?\n[\s\S]*?\n\1@/g, ' ')
    .replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, (s) => (/hookspath/i.test(s) ? s : ' '));
  if (/core\.hookspath/i.test(c) && ![TURN_ON, 'git config --get core.hooksPath'].includes(command.trim())) {
    return `Blocked: this would change or skip the git hooks. The only allowed setting is: ${TURN_ON}`;
  }
  const calls = [...c.matchAll(/\bgit(?:\.exe)?\b[^|;&\n]*?\s(commit|push)(?=\s|$)([^|;&\n]*)/gi)];
  if (!calls.length) return '';
  // -n means --no-verify for a commit, but only a dry run for a push.
  if (calls.some(([, verb, rest]) => (/^commit$/i.test(verb) ? /\s(--no-veri\w*|-[a-z]*n[a-z]*)(?=\s|$)/i : /\s--no-veri\w*(?=\s|$)/i).test(rest))) {
    return 'Blocked: --no-verify skips the checks. Run it without. If a check is wrong, ask the person.';
  }
  let path = '';
  try {
    path = execFileSync('git', ['config', '--get', 'core.hooksPath'], { cwd: process.env.CLAUDE_PROJECT_DIR, encoding: 'utf8' }).trim();
  } catch { /* not set */ }
  return path === '.githooks' ? '' : `Blocked: the git hooks are off in this clone. Turn them on first: ${TURN_ON}`;
}

let message = 'Blocked: the commit guard could not read this command.';
try {
  message = problem(String(JSON.parse(readFileSync(0, 'utf8')).tool_input.command));
} catch { /* unreadable input stays blocked */ }
if (message) {
  console.error(message);
  process.exit(2);
}
