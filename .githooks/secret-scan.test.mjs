import test from 'node:test';
import assert from 'node:assert/strict';
import { privateFile, secretIn } from './secret-scan.mjs';

// Built from pieces so that this file does not itself look like it holds a secret.
const aws = 'AKIA' + 'ABCDEFGH12345678';
const value = 'a1b2c3d4'.repeat(4);

test('real key formats are refused everywhere, including in tests', () => {
  for (const path of ['src/a.js', 'test/a.test.mjs']) {
    assert.equal(secretIn(`const k = '${aws}';`, path), 'AWS access key');
    assert.equal(secretIn('-----BEGIN ' + 'RSA PRIVATE KEY-----', path), 'private key');
    assert.equal(secretIn('ghp_' + 'x1'.repeat(18), path), 'GitHub token');
  }
});

test('a hard-coded secret is refused in code but allowed as a made-up value in a test', () => {
  assert.equal(secretIn(`origin_secret = "${value}"`, 'infra/main.tf'), 'hard-coded secret');
  assert.equal(secretIn(`password: '${value}'`, 'api/test/x.test.mjs'), undefined);
});

test('ordinary code is not a secret', () => {
  for (const line of ['const token = session.get("token");', 'password = var.db_password', 'secret: process.env.ORIGIN_SECRET,']) {
    assert.equal(secretIn(line, 'src/a.js'), undefined);
  }
});

test('private files are recognised, examples are not', () => {
  for (const f of ['.env', 'api/.env.local', 'infra/terraform.tfstate', 'x/server.pem', 'db.sqlite3']) assert.ok(privateFile(f), f);
  for (const f of ['.env.example', 'src/env.js', 'docs/keys.md']) assert.ok(!privateFile(f), f);
});
