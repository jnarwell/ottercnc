// Entry point. ?mock=1 installs the in-page mock backend (the twin's machine mock plus Studio's
// intent / learn / approvals fixtures) before anything calls /api.
const q = new URLSearchParams(location.search);
const mock = q.get('mock') === '1';
if (mock) await import('../mock/mock.js');
const { start } = await import('./app.js');
start({ mock }).catch(e => {
  console.error('Studio failed to start', e);
  document.body.insertAdjacentHTML('beforeend', '<div style="position:fixed;inset:auto 12px 34px auto;padding:10px;background:#fff1f0;border:1px solid #cf222e;font:12px system-ui;z-index:2000">Studio failed to start: see the console.</div>');
});
