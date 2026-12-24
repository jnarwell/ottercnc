// The shell cut (docs/ux/cuts/shell.md): what Control reads for a machine with no link, and how a
// setup field's placeholder reads.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { profileOnly, droSource } from '../js/ws/dro.js';
import { placeholderOf } from '../js/ui/setup.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const twin = { connected: true, state: 'Idle', mpos: [-10, -20, -5], wpos: [0, 0, 0], mock: true };

test('a machine with no link reads nothing, whatever the server is connected to', () => {
  const s = { twin, frame: 'work', settings: { active_machine: 'p', machines: [{ id: 'p', name: 'Shapeoko 4 XL', connection: { kind: 'profile-only' } }] } };
  assert.equal(profileOnly(s), true);
  assert.equal(droSource(s).tw, null, 'the simulator position is not this machine\'s');
  const sim = { ...s, settings: { active_machine: 'm', machines: [{ id: 'm', name: 'Sim', connection: { kind: 'this-server' } }] } };
  assert.equal(profileOnly(sim), false);
  assert.ok(droSource(sim).tw, 'a linked machine reads the twin');
});

test('a number placeholder reads as an example, words as written', () => {
  assert.equal(placeholderOf({ placeholder: '12' }), 'e.g. 12');
  assert.equal(placeholderOf({ placeholder: '0.5' }), 'e.g. 0.5');
  assert.equal(placeholderOf({ placeholder: '192.168.1.40' }), 'e.g. 192.168.1.40');
  assert.equal(placeholderOf({ placeholder: 'Not known' }), 'Not known');
  assert.equal(placeholderOf({}), '');
});

test('the shell keeps one way to each thing: no bell, no view toolbars, no marking menu, no dock extras', () => {
  const html = readFileSync(join(ROOT, 'index.html'), 'utf8');
  assert.doesNotMatch(html, /id="bell"|id="navbar"|id="browserMore"/);
  const panes = readFileSync(join(ROOT, 'js/ws/control_panes.js'), 'utf8');
  assert.doesNotMatch(panes, /soundView|recordingPane|togglePip/);
  const pal = readFileSync(join(ROOT, 'js/palette.js'), 'utf8');
  assert.doesNotMatch(pal, /markingMenu|studio\.edit\.repeat/);
  const settings = readFileSync(join(ROOT, 'js/views/settings.js'), 'utf8');
  assert.match(settings, /3D view shows/, 'the view layers moved to Settings');
});
