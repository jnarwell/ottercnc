// A setup sheet covers the title bar's STOP: any flow with a page that moves must carry its own STOP.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../js/ui/setup.js', import.meta.url), 'utf8');
const css = readFileSync(new URL('../css/setup.css', import.meta.url), 'utf8');

test('setup sheet adds a STOP button when the flow moves or cuts', () => {
  assert.match(src, /movesSomewhere\s*=\s*!flow\.readOnlyMachine && \(!!flow\.cuts\s*\|\|\s*\(flow\.steps \|\| \[\]\)\.some\(st => st && st\.moves\)\)/);
  assert.match(src, /class: 'stop sa-stop'[\s\S]{0,200}app\.stop\(/);
  assert.match(src, /card\.append\(\.\.\.\[stopB,/);
});

test('the sheet STOP sits above the card content', () => {
  assert.match(css, /\.sa-stop\s*\{[^}]*position: absolute[^}]*z-index: 2/);
});

test('a Haas job sheet (the machine is only read) carries no STOP of its own', () => {
  const flow = readFileSync(new URL('../js/flows/job_setup.js', import.meta.url), 'utf8');
  assert.match(flow, /id: 'job-setup'[^\n]*readOnlyMachine: haas/);
});
