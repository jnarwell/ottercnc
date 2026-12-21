// Entry point. ?mock=1 installs the in-page mock backend before anything calls /api.
const mock = new URLSearchParams(location.search).get('mock') === '1';
if (mock) await import('../mock.js');
const { start } = await import('./app.js');
start({ mock });
