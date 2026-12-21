// Log strip: the server's recent log lines (/api/status .log). Sticks to the bottom unless
// you scrolled up to read.
import { h, iconButton, toast } from './dom.js';

export function logPane(ctx, ws) {
  const body = ws.body('log');
  const pre = h('div', { class: 'logtxt mono' });
  body.append(pre);
  const copy = iconButton({ icon: 'save', tip: 'Copy the log', kind: 'ghost', size: 'sm', onClick: () => {
    navigator.clipboard.writeText(((ctx.getState().bench || {}).log || []).join('\n')).then(() => toast('Log copied', 'ok'), () => toast('Copy refused by the browser', 'bad'));
  } });
  ws.tools('log').append(copy);
  let last = '';
  function update(s, ch) {
    if (!ch.includes('bench')) return;
    const lines = (s.bench && s.bench.log) || [];
    const key = lines.join('\n');
    if (key === last) return;
    last = key;
    const stick = body.scrollTop + body.clientHeight >= body.scrollHeight - 8;
    pre.replaceChildren(...lines.map(l => {
      const m = /^(\d\d:\d\d:\d\d)\s(.*)$/.exec(l);
      const cls = /STOP|FAIL|error|refus|trip/i.test(l) ? 'bad' : /warn|not homed|alarm/i.test(l) ? 'warn' : '';
      return h('div', { class: `ll ${cls}` }, m ? h('span', { class: 'lt' }, m[1]) : null, m ? m[2] : l);
    }));
    if (stick) body.scrollTop = body.scrollHeight;
    ws.sub('log').textContent = lines.length ? lines[lines.length - 1].slice(9, 90) : '';
  }
  return { update };
}
