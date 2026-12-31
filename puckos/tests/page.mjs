// The page of ./build.sh web in a real browser (Chrome, without a window): touched, cut off, loaded again, on a phone.
//     node tests/page.mjs build/web [where the pictures go]
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, normalize, sep } from 'node:path';

const web = process.argv[2], pictures = process.argv[3];
const TYPES = { html: 'text/html; charset=utf-8', wasm: 'application/wasm' };
const server = createServer((ask, answer) => {
  const file = join(web, normalize('/' + ask.url.split('?')[0]).replace(/\/$/, '/index.html'));
  if (!existsSync(file)) { answer.writeHead(404); answer.end(); return; }
  answer.writeHead(200, { 'content-type': TYPES[file.split('.').pop()] || 'text/plain' }); answer.end(readFileSync(file));
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));

const profile = mkdtempSync(join(realpathSync(tmpdir()), 'puckos-page-'));
const chrome = spawn(process.env.CHROME || 'google-chrome', ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
  '--no-first-run', '--disable-gpu', '--disable-extensions', '--disable-background-networking', 'about:blank'], { stdio: 'ignore' });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = 0;
const check = (what, good) => { console.log(`${good ? 'ok    ' : 'FAILED'} ${what}`); if (!good) failed++; };

try {
  const port = join(profile, 'DevToolsActivePort');
  for (let i = 0; i < 100 && !existsSync(port); i++) await wait(100);
  const [number] = readFileSync(port, 'utf8').split('\n');
  const [tab] = (await (await fetch(`http://127.0.0.1:${number}/json/list`)).json()).filter((t) => t.type === 'page');
  const line = new WebSocket(tab.webSocketDebuggerUrl), waiting = new Map(), wrong = [];
  await new Promise((r) => line.addEventListener('open', r));
  let n = 0;
  line.addEventListener('message', (m) => {
    const d = JSON.parse(m.data);
    if (d.id) { waiting.get(d.id)(d.result ?? d.error); waiting.delete(d.id); }
    if (d.method === 'Runtime.exceptionThrown') wrong.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
    if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') wrong.push(JSON.stringify(d.params.args));
  });
  const ask = (method, params = {}) => new Promise((r) => { waiting.set(++n, r); line.send(JSON.stringify({ id: n, method, params })); });
  const js = async (code) => (await ask('Runtime.evaluate', { expression: code, awaitPromise: true, returnByValue: true })).result?.value;
  const size = (w, h, phone = false) => ask('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: phone ? 2 : 1, mobile: phone });
  const open = async () => { await ask('Page.navigate', { url: `http://127.0.0.1:${server.address().port}/` }); for (let i = 0; i < 100; i++) { await wait(50); if (await js('document.getElementById("dark")?.hidden')) return true; } return false; };
  const picture = async (name) => { if (pictures) writeFileSync(join(pictures, `page-${name}.png`), Buffer.from((await ask('Page.captureScreenshot', { format: 'png' })).data, 'base64')); };
  const touch = async (x, y) => {      // a place on the instrument's screen
    const r = await js('(() => { const r = document.getElementById("screen").getBoundingClientRect(); return [r.left, r.top, r.width / 800]; })()');
    const at = { x: r[0] + x * r[2], y: r[1] + y * r[2], button: 'left', clickCount: 1 };
    await ask('Input.dispatchMouseEvent', { type: 'mousePressed', ...at }); await wait(60);
    await ask('Input.dispatchMouseEvent', { type: 'mouseReleased', ...at }); await wait(160);
  };
  const press = (id) => js(`document.getElementById(${JSON.stringify(id)}).click()`);
  // how the screen looks, as a number: the sum over a part of it
  const look = (x, y, w, h) => js(`(() => { const d = document.getElementById("screen").getContext("2d").getImageData(${x}, ${y}, ${w}, ${h}).data; let a = 0, r = 0, b = 0; for (let i = 0; i < d.length; i += 4) { r += d[i]; a += d[i + 1]; b += d[i + 2]; } return [r, a, b].map((v) => Math.round(v / d.length * 4)); })()`);

  await ask('Runtime.enable'); await ask('Page.enable');
  await size(1280, 900);
  check('it starts', await open());
  await wait(300); await picture('new');
  const idle = await look(30, 80, 460, 300);
  check('the plate is there', idle[2] > 8);
  await touch(654, 125); await touch(586, 176); await press('x60'); await touch(181, 546);
  await wait(4000); await picture('running');
  const hot = await look(30, 80, 400, 270);
  check('it heats: the plate is warm-coloured', hot[0] > hot[2] && hot[0] > 60);
  await press('x1'); await press('short'); await wait(400);
  check('the plug is out', !(await js('document.getElementById("dark").hidden')));
  await wait(1700); await picture('after-the-cut');
  check('and in again', await js('document.getElementById("dark").hidden'));
  check('what it was at was kept', JSON.parse(await js('localStorage.getItem("puckos-files-1")')).files.now?.includes('the power was out for 3 min'));
  check('loaded again, it is still at it', await open());
  await wait(500);
  check('and says so', JSON.parse(await js('localStorage.getItem("puckos-files-1")')).files.now?.split('the power was out').length >= 3);
  await press('loose'); await wait(600); await picture('broken');
  const red = await look(30, 80, 700, 300);
  check('a loose sensor shows in red', red[0] > red[1] * 1.8);
  await press('mend');
  await size(720, 1000); await wait(300); await picture('beside-a-chat');
  check('no sideways scrolling beside a chat', await js('document.documentElement.scrollWidth <= innerWidth'));
  await size(400, 860, true); await wait(400); await picture('phone');
  check('no sideways scrolling on a phone', await js('document.documentElement.scrollWidth <= innerWidth'));
  await press('over'); await press('over'); await wait(300);
  check('it is as new', !JSON.parse(await js('localStorage.getItem("puckos-files-1")') || '{"files":{}}').files.now);
  check(`nothing went wrong on the page${wrong.length ? `: ${wrong.join('; ')}` : ''}`, !wrong.length);
} finally {
  chrome.kill(); await wait(400); server.close();
  const real = realpathSync(profile);  // (made up there, by us: nothing else is ever deleted)
  if (real.startsWith(realpathSync(tmpdir()) + sep + 'puckos-page-')) rmSync(real, { recursive: true, force: true, maxRetries: 5 });
}
process.exit(failed ? 1 : 0);
