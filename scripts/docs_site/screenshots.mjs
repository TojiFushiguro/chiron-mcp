// Takes the docs' screenshots of the Ask page, from a running Ask on made-up patients, and
// writes them to scripts/docs_site/img/ as WebP. build.py copies that folder into the site.
//
//   node --experimental-websocket scripts/docs_site/screenshots.mjs [--ask http://localhost:8921]
//        [--dataset synthea-10k] [--only answer,chart,...] [--keep-open]
//
// What it needs:
//   - Google Chrome (it runs one of its own, with nothing on screen).
//   - An Ask that answers without a sign-in, on a dataset of made-up patients, as an ordinary
//     account with names off: CHIRON_MCP_USERNAME=demouser, CHIRON_MCP_MAX_ACCESS_LEVEL=deid,
//     the code tool on (CHIRON_MCP_CODE=1, with its runner), group chats on, a model menu that
//     lists Haiku 5.5 first and Opus 5.5 second, and an empty CHIRON_MCP_STATE_DIR, so the
//     sidebar holds only the chats this script makes. Bind it to this machine only
//     (CHIRON_MCP_WEB_HOST=127.0.0.1).
//
// It asks real questions, so the model is called: a few cents with Haiku, more for the one
// code question, which goes to Opus. Answers differ a little from run to run; look at every
// picture before you keep it. Nothing here names a site or a person: the account is the
// demo's, and the patients are made up.
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = join(HERE, 'img');
const args = process.argv.slice(2);
const opt = (name, dflt) => { const i = args.indexOf('--' + name); return i >= 0 ? args[i + 1] : dflt; };
const ASK = opt('ask', 'http://localhost:8921').replace(/\/$/, '');
const DATASET = opt('dataset', 'synthea-10k');
const ONLY = (opt('only', '') || '').split(',').filter(Boolean);
const WIDTH = 1280, HEIGHT = 800, SCALE = 2, QUALITY = 88;
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ------------------------------------------------------------------------------ the browser
const port = 9800 + Math.floor(Math.random() * 150);
const profile = mkdtempSync(join(tmpdir(), 'ask-docs-shots-'));
const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  '--hide-scrollbars', '--no-first-run', '--disable-extensions', `--window-size=${WIDTH},${HEIGHT}`, 'about:blank'], { stdio: 'ignore' });
let target = null;
for (let i = 0; i < 60 && !target; i++) {
  await sleep(250);
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === 'page'); } catch (_) { /* not up yet */ }
}
if (!target) { chrome.kill(); throw new Error('Chrome did not start'); }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener('open', r));
let seq = 0;
const waiting = new Map();
const errors = [];
ws.addEventListener('message', m => {
  const d = JSON.parse(m.data);
  if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); }
  else if (d.method === 'Runtime.exceptionThrown') errors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
});
const send = (method, params = {}) => new Promise((res, rej) => {
  const i = ++seq;
  waiting.set(i, d => (d.error ? rej(new Error(method + ': ' + d.error.message)) : res(d.result)));
  ws.send(JSON.stringify({ id: i, method, params }));
});
const ev = async expr => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
};
async function done() {
  ws.close(); chrome.kill(); await sleep(300);
  try { rmSync(profile, { recursive: true, force: true }); } catch (_) { /* gone */ }
}
await send('Page.enable');
await send('Runtime.enable');
await send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: SCALE, mobile: false });

// ------------------------------------------------------------------------------ the Ask page
async function load() {
  await send('Page.navigate', { url: `${ASK}/?dataset=${encodeURIComponent(DATASET)}` });
  for (let i = 0; i < 60; i++) {
    await sleep(250);
    if (await ev(`!!document.querySelector('.hero .card') || !!document.querySelector('.turn')`)) break;
  }
  await sleep(800);
}
const until = async (expr, seconds, what) => {
  for (let i = 0; i < seconds * 2; i++) { if (await ev(expr)) return; await sleep(500); }
  throw new Error('waited too long for ' + what);
};
// Types a question as a person would and sends it. With an Opus offer on screen, "yes" or
// "no" answers it (or leaves it showing when opus is null).
async function ask(question, { opus = undefined } = {}) {
  await ev(`(() => { const q = document.getElementById('q'); q.focus(); q.value = ${JSON.stringify(question)};
    q.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('send').click(); })()`);
  await sleep(700);
  if (await ev(`!document.getElementById('opus-offer').hidden`)) {
    if (opus === null) return 'offer';
    await ev(`document.getElementById(${JSON.stringify(opus === 'yes' ? 'opus-yes' : 'opus-no')}).click()`);
  }
  await answered();
  return 'answered';
}
async function answered() {
  await sleep(1500);
  await until(`document.getElementById('send').getAttribute('aria-label') === 'Send'`, 400, 'the answer');
  await sleep(2500);   // charts draw, follow-ups arrive
}
// Deletes the open chat, through the page's own Delete and its confirmation.
const deleteOpenChat = async () => {
  await ev(`document.querySelector('#chats .chat-item.active .del').click()`);
  await sleep(500);
  await ev(`document.querySelector('#chats .confirm .yes').click()`);
  await sleep(1200);
};
const floating = async on => { await ev(`document.querySelector('.composer-wrap').style.visibility = ${on ? "''" : "'hidden'"}`); await sleep(200); };
const newChat = async () => { await ev(`document.getElementById('new-chat').click()`); await sleep(1200); };
const lastTurn = `[...document.querySelectorAll('#thread .turn')].pop()`;

// A picture of one part of the page: its box (CSS pixels, in the window), with room around it.
async function shoot(name, rectExpr, { pad = 20, padTop = pad, padBottom = pad, maxHeight = HEIGHT, inside = null } = {}) {
  const r = await ev(`(() => { const b = (${rectExpr}); return b && { x: b.left, y: b.top, w: b.width, h: b.height }; })()`);
  if (!r) throw new Error('nothing to photograph for ' + name);
  const lim = inside ? await ev(`(() => { const b = document.querySelector(${JSON.stringify(inside)}).getBoundingClientRect(); return { top: b.top, bottom: b.bottom }; })()`)
    : { top: 0, bottom: HEIGHT };
  const x = Math.max(0, r.x - pad), y = Math.max(lim.top, r.y - padTop);
  const clip = { x, y, width: Math.min(WIDTH - x, r.w + 2 * pad), height: Math.min(lim.bottom - y, maxHeight, r.y + r.h + padBottom - y), scale: 1 };
  const shot = await send('Page.captureScreenshot', { format: 'webp', quality: QUALITY, clip });
  writeFileSync(join(OUT, name + '.webp'), Buffer.from(shot.data, 'base64'));
  console.log(`${name}.webp  ${Math.round(clip.width)} x ${Math.round(clip.height)} (CSS px, at ${SCALE}x)`);
}
const box = sel => `document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect()`;
const union = (...exprs) => `(() => { const rs = [${exprs.join(',')}]; const l = Math.min(...rs.map(r => r.left)), t = Math.min(...rs.map(r => r.top));
  const ri = Math.max(...rs.map(r => r.right)), bo = Math.max(...rs.map(r => r.bottom)); return { left: l, top: t, width: ri - l, height: bo - t }; })()`;
// Scrolls the conversation so that `el` starts near the top of it.
const scrollTo = async (el, top = 24) => {
  await ev(`(() => { const s = document.getElementById('scroller'), e = ${el}; s.scrollTop += e.getBoundingClientRect().top - s.getBoundingClientRect().top - ${top}; })()`);
  await sleep(600);
};

// ------------------------------------------------------------------------------ the pictures
mkdirSync(OUT, { recursive: true });
const want = name => !ONLY.length || ONLY.includes(name) || (name === 'opus-offer' && ONLY.includes('code'));
await load();

// the new chat page's own column: its heading, the starter cards and the question box (the list of chats has a picture of its own)
const column = `(() => { const hero = document.querySelector('#thread .hero'), a = hero.getBoundingClientRect();
  const t = hero.querySelector('h2').getBoundingClientRect(), c = document.getElementById('composer').getBoundingClientRect();
  const l = Math.min(a.left, c.left), r = Math.max(a.right, c.right);
  return { left: l, top: t.top, width: r - l, height: c.bottom - t.top }; })()`;
if (want('new-chat')) await shoot('new-chat', column, { pad: 28, padTop: 40, padBottom: 24 });

// An answer: the figure first, the Query button, two follow-ups, and Trace, Report a problem
// and Save question under it.
if (want('answer') || want('trace')) await ask('How many patients have asthma?', { opus: 'no' });
if (want('answer')) {
  await floating(false);
  await scrollTo(lastTurn);
  await shoot('answer', `${lastTurn}.getBoundingClientRect()`, { pad: 28, padBottom: 20, inside: '#scroller' });
  await floating(true);
}
// The trace of that answer, opened: its figures, what happened and the checks (the timeline
// below them is left out). The question box is hidden for the picture: it floats over the
// conversation.
if (want('trace')) {
  const traceBtn = `[...${lastTurn}.querySelectorAll('.trace-bar')].find(b => /Trace/.test(b.textContent))`;
  await ev(`${traceBtn}.click()`);
  await sleep(1500);
  await floating(false);
  await scrollTo(`${lastTurn}.querySelector('.trace-slot')`, 18);
  const checks = `[...${lastTurn}.querySelectorAll('.trace .tr-sec')].find(s => /^\\s*Checks/i.test((s.querySelector('h4') || {}).textContent || ''))`;
  // from the row of buttons down to the end of the checks, as wide as the panel
  await shoot('trace', `(() => { const b = ${traceBtn}.getBoundingClientRect(), p = ${lastTurn}.querySelector('.trace').getBoundingClientRect(),
    c = ${checks}.getBoundingClientRect(), l = Math.min(b.left, p.left);
    return { left: l, top: b.top, width: Math.max(b.right, p.right) - l, height: c.bottom - b.top }; })()`, { pad: 24, padTop: 10, padBottom: 14, inside: '#scroller' });
  await floating(true);
  await ev(`${traceBtn}.click()`);
}

// A chart: the question, the answer's words and the chart under them (for the Overview), and
// the chart alone, with its Image, Excel and Table buttons. The model puts its table before or
// after the chart as it likes; the picture wants the chart right under the words, so an answer
// with the table first is deleted and the question asked again, at most four times.
if (want('chart') || want('overview')) {
  const chartFirst = `(() => { const a = ${lastTurn}.querySelector('.answer'), f = a && a.querySelector('figure.ac'), t = a && a.querySelector('table');
    return !!f && (!t || !!(f.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING)); })()`;
  let tries = 0;
  for (;;) {
    tries++;
    await newChat();
    await ask('Break down asthma patients by gender and race. Chart it', { opus: 'no' });
    if (await ev(chartFirst) || tries === 4) break;
    await deleteOpenChat();
  }
  if (!await ev(chartFirst)) console.log('note: after 4 tries the table still came before the chart; overview.webp shows both');
  await floating(false);
  await scrollTo(lastTurn);
  if (want('overview')) {
    await shoot('overview', `(() => { const t = ${lastTurn}.getBoundingClientRect(), f = ${lastTurn}.querySelector('figure.ac').getBoundingClientRect();
      return { left: t.left, top: t.top, width: t.width, height: f.bottom - t.top }; })()`, { pad: 28, padBottom: 8, inside: '#scroller' });
  }
  if (want('chart')) {
    await scrollTo(`${lastTurn}.querySelector('figure.ac')`, 40);
    await shoot('chart', `${lastTurn}.querySelector('figure.ac').getBoundingClientRect()`, { pad: 16, padTop: 8, padBottom: 8, inside: '#scroller' });
  }
  await floating(true);
}

// The code tool: the Opus offer first, then the block with the code that ran: what ran it,
// how long it took, and the code. When the code also drew a chart, the chart sits between
// the two and the code falls out of the picture, so that answer is deleted and the question
// asked again, at most three times.
// The Opus offer shows above the question box when a code question is sent with another model
// chosen. The new chat page behind the box is hidden for it, so the picture holds the two alone.
const CODE_Q = 'Is asthma more common in women than men? Use a chi-square test.';
const offerShot = async () => {
  await ev(`document.querySelector('#thread .hero').style.visibility = 'hidden'`);
  await shoot('opus-offer', union(box('#opus-offer'), box('#composer')), { pad: 20 });
  await ev(`document.querySelector('#thread .hero').style.visibility = ''`);
};
if (want('opus-offer') && !want('code')) {
  // the offer alone costs nothing: it shows before the question goes anywhere, and is put away unsent
  await newChat();
  if (await ask(CODE_Q, { opus: null }) === 'offer') {
    await offerShot();
    await ev(`(() => { document.getElementById('opus-offer').hidden = true; const q = document.getElementById('q');
      q.value = ''; q.dispatchEvent(new Event('input', { bubbles: true })); })()`);
  } else console.log('note: no Opus offer: list an Opus model, choose another, and switch the code tool on');
}

if (want('code')) {
  const q = CODE_Q;
  const run = `[...${lastTurn}.querySelectorAll('.code-run')].pop()`;
  const codeOnly = `(() => { const r = ${run}; return !!r && !r.querySelector('img, canvas, figure, .js-plotly-plot'); })()`;
  for (let tries = 1; ; tries++) {
    await newChat();
    if (await ask(q, { opus: null }) === 'offer') {
      if (tries === 1 && want('opus-offer')) await offerShot();
      await ev(`document.getElementById('opus-yes').click()`);
      await answered();
    }
    if (await ev(codeOnly) || tries === 3) break;
    await deleteOpenChat();
  }
  if (!await ev(codeOnly)) console.log('note: the code drew a chart all three times; code.webp shows the chart, not the code');
  const show = `[...${run}.querySelectorAll('button')].find(b => /^Show code$/.test(b.textContent.trim()))`;
  if (await ev(`!!${show}`)) { await ev(`${show}.click()`); await sleep(800); }
  await floating(false);
  await scrollTo(run, 40);
  await shoot('code', `${run}.getBoundingClientRect()`, { pad: 16, padTop: 3, padBottom: 8, maxHeight: 520, inside: '#scroller' });
  await floating(true);
}

// The sidebar: a saved chat, today's chats, and the note on how many are kept.
if (want('sidebar')) {
  await load();
  await ev(`(() => { const b = document.querySelector('#chats .save:not(.on)'); if (b) b.click(); })()`);
  await sleep(1500);
  // down to the note on how many chats are kept (the space under it is left out)
  await shoot('sidebar', `(() => { const s = document.getElementById('sidebar').getBoundingClientRect(), n = document.querySelector('#chats .keep-note').getBoundingClientRect();
    return { left: s.left, top: s.top, width: s.width, height: n.bottom - s.top + 12 }; })()`, { pad: 0, padBottom: 12 });
}

if (errors.length) console.log('page errors:', errors.slice(0, 3).join(' | '));
if (!args.includes('--keep-open')) await done();
