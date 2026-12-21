// The Sequence editor's shelf (reference): Add move (one of the seven kinds, or a move set),
// Move sets (an approach to each SAVED position from /api/positions, and sets saved in this
// browser), and Save set (a From / Through range of the current blocks, under a name).
import { $, $$, svgIcon, esc, message } from './ui.js';
import { KINDS, ADD_ORDER, block, approachSet, storeSets } from './seqmodel.js';

export function shelfHTML(view, { blocks, sets, positions }) {
  const save = view === 'save', isSets = view === 'sets';
  const name = save ? 'Save moves' : isSets ? 'Move sets' : 'Add move';
  const back = isSets ? `<button class="text back" id="singleMoves">${svgIcon('next')}Moves</button>` : '';
  let body;
  if (save) {
    const options = blocks.map((b, i) => `<option value="${i}">${i + 1} · ${KINDS[b.kind]}</option>`).join('');
    body = '<label class="field">Set name<input id="setName" maxlength="48" placeholder="e.g. Exit fixture"></label>' +
      `<div class="grid2"><label class="field">From<select id="setFrom">${options}</select></label><label class="field">Through<select id="setTo">${options}</select></label></div>` +
      '<small>Saved in this browser. Relative moves keep their offsets.</small><button class="primary" id="storeSet">Save set</button>';
  } else if (isSets) {
    const approach = positions.map((q, i) => `<button class="secondary" data-approach="${i}"><span>Approach ${esc(q.name)}</span><small>3 moves</small></button>`).join('');
    const saved = sets.map((q, i) => `<div class="row"><button class="secondary flex" data-saved="${i}"><span>${esc(q.name)}</span><small>${q.blocks.length} steps</small></button>` +
      `<button aria-label="Delete saved set ${esc(q.name)}" data-forget="${i}">${svgIcon('close')}</button></div>`).join('');
    body = `<div class="choiceList">${approach}${saved}</div>` +
      (approach || saved ? '' : '<small>No saved positions or sets yet. Save a position on the Continuous or Step tab, or Save set here.</small>');
  } else {
    body = '<div class="moveTypes">' + ADD_ORDER.map(k => `<button class="secondary" data-create="${k}">${KINDS[k]}${k === 'down' ? ' Z↓' : k === 'lift' ? ' Z↑' : ''}</button>`).join('') +
      `<button class="secondary showSets" id="openSets">${svgIcon('bookmark')}Move sets${svgIcon('next')}</button></div>` +
      '<small>Or click the model to add a point there.</small>';
  }
  return `<div class="row shelfHead">${back}<h3>${name}</h3><button class="tiny" id="closeShelf" aria-label="Cancel ${name.toLowerCase()}">${svgIcon('close')}</button></div>${body}`;
}

/**
 * Wire the shelf. env: {blocks, sets, positions, endPoint(), safeZ(), add(blocks), open(view), close(), setSets(sets)}
 */
export function bindShelf(view, env) {
  $('closeShelf').onclick = () => env.close();
  if (view === 'save') {
    $('setTo').value = String(env.blocks.length - 1);
    $('storeSet').onclick = () => {
      const title = $('setName').value.trim(), first = +$('setFrom').value, last = +$('setTo').value;
      if (!title || first > last) {
        const bad = $(!title ? 'setName' : 'setFrom');
        bad.setCustomValidity(!title ? 'Name this set' : 'Choose the first step of the range');
        bad.reportValidity();
        return;
      }
      const sets = [...env.sets, { name: title, blocks: env.blocks.slice(first, last + 1) }];
      env.setSets(sets);
      message(storeSets(sets) ? 'Saved under Add move · Move sets' : 'Saved for this session only');
      env.close();
    };
    for (const f of $$('#moveShelf input,#moveShelf select')) f.oninput = () => { $('setName').setCustomValidity(''); $('setFrom').setCustomValidity(''); };
    $('setName').focus({ preventScroll: true });
    return;
  }
  if (view === 'sets') {
    $('singleMoves').onclick = () => env.open('add');
    for (const b of $$('[data-approach]')) b.onclick = () => env.add(approachSet(env.positions[+b.dataset.approach].mpos, env.safeZ()));
    for (const b of $$('[data-saved]')) b.onclick = () => env.add(env.sets[+b.dataset.saved].blocks);
    for (const b of $$('[data-forget]')) {
      b.onclick = () => {
        if (b.dataset.confirm !== 'yes') { b.dataset.confirm = 'yes'; b.textContent = 'Delete?'; return; }
        const sets = env.sets.filter((_, i) => i !== +b.dataset.forget);
        env.setSets(sets);
        storeSets(sets);
        env.open('sets');
      };
    }
    return;
  }
  $('openSets').onclick = () => env.open('sets');
  for (const b of $$('[data-create]')) {
    b.onclick = () => {
      const k = b.dataset.create, p = env.endPoint(), safe = env.safeZ(), lo = env.zLow();
      const point = {
        back: [0, 5, 0], by: [5, 0, 0],
        lift: [0, 0, Math.max(p[2], safe)], down: [0, 0, Math.max(lo, p[2] - 5)],
      }[k] || p;
      env.add([block(k, point, k === 'xy' ? 1500 : k === 'lift' || k === 'down' ? 300 : 600)]);
    };
  }
}
