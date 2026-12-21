// Control before any machine exists: one clear card, two buttons that act. The simulator counts
// as a machine, so a person without hardware is one click from a working Control tab.
import { h, $ } from '../core/dom.js';
import { button } from '../ui/components.js';

export function lockedView(app) {
  return {
    id: 'locked', browserTitle: '', view: 'center',
    enter() {
      const sim = (app.getState().caps || {}).sim;
      $('center').replaceChildren(h('div', { class: 'center-pane lockpane' },
        h('div', { class: 'lockcard' },
          h('h2', {}, 'Add a machine first'),
          null,
          h('div', { class: 'row' },
            button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openFirstRun({ step: 'machines' }) }),
            button(sim ? 'Use the simulator' : 'Use this Studio\'s machine', { icon: 'machine', onClick: async () => {
              const r = await app.post('/api/studio/machines', { from: 'this-server' });
              if (r.ok) { app.set({ settings: r.data }); app.reenter(); }
            } }),
            button('Machines tab', { icon: 'machine', kind: 'ghost', onClick: () => app.setTab('machines') })))));
    },
    leave() {},
  };
}
