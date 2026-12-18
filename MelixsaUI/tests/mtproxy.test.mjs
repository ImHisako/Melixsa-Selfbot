import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = readFileSync(new URL('../src/lib/mtproxy.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
});
const { parseMTProxyLink } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`);

test('Telegram links preserve the port, IPv6 and base64 secret characters', () => {
  for (const prefix of ['https://t.me/proxy?', 'tg://proxy?']) {
    const link = prefix + 'port=8443&server=2001%3Adb8%3A%3A1&secret=a+b%2Bc%2F%3D';
    assert.deepEqual(parseMTProxyLink(link), { host: '2001:db8::1', port: '8443', secret: 'a+b+c/=' });
  }
});

test('invalid links never partially populate fields', () => {
  const link = 'https://t.me/proxy?server=example.org&port=443&secret=abc';
  for (const input of ['tg://proxy?port=443', link.replace('t.me', 'example.org'), link.replace('443', '0'),
    link.replace('443', '65536'), link.replace('443', '443.5'), link + '&secret=def']) {
    assert.equal(parseMTProxyLink(input), null);
  }
});
