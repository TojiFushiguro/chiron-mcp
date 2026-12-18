// No text can freeze the Ask page while it reads an answer.
//
// The pages (chiron_mcp/webui) read questions, answers, chart and report text and the code
// tool's output with regular expressions, in the browser of whoever opens the conversation.
// A pattern written carelessly reads the rest of a text again from every position of it, so
// one long run of spaces in an answer (which text planted in the data can ask a model to
// write) takes time that grows with the square of its length, and the tab of everyone the
// conversation is shared with stops answering. tests/slow_patterns.py checks the same for
// the server's patterns; this is the pages' half.
//
//   [found]    every pattern in the pages' own scripts is found (a small tokenizer tells a
//              pattern from a division), and each one put together while the page runs is
//              known to this suite by name;
//   [same]     the pages' small functions that stand in for a pattern (endTrim, noTags, ...)
//              give exactly what the pattern gave, on many made-up texts;
//   [time]     each pattern, used every way a page can use one, reads the longest text a page
//              is given (LONGEST characters) in under LIMIT seconds, on texts made to be slow
//              for it. In node (the pattern engine of Chrome, Edge and Firefox) and, where
//              the machine has it (a Mac), in jsc (Safari's): the two are fast and slow on
//              different patterns.
//
//   node tests/page_patterns.mjs          (or: python tests/page_patterns.py)
//   node tests/page_patterns.mjs -v       also list what was found
//
// Exit code 0 means every check held.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEBUI = path.join(HERE, '..', 'chiron_mcp', 'webui');
const VERBOSE = process.argv.includes('-v');
const LONGEST = Number(process.env.PAGE_LONGEST || 200000);   // webapp.MAX_ANSWER: the longest answer
const LIMIT = 0.5;                                             // seconds
const fails = [], notes = [];
function check(name, ok, detail = '') {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  ${String(detail).slice(0, ok ? 300 : 3000)}`);
  if (!ok) fails.push(name);
}
function note(text) { console.log(`NOTE  ${text}`); notes.push(text); }

// --- reading the scripts ------------------------------------------------------------------
// Strings, templates (with the code inside ${...}), comments and pattern literals, enough to
// tell a pattern from a division and to match brackets outside of all of them.
function tokens(code, firstLine = 1) {
  const out = [], n = code.length, stack = [];
  let i = 0, line = firstLine, last = 'o', depth = 0;
  const templateText = () => {
    while (i < n) {
      const c = code[i];
      if (c === '\\') { i += 2; continue; }
      if (c === '`') { i++; return 'end'; }
      if (c === '$' && code[i + 1] === '{') { i += 2; return 'code'; }
      if (c === '\n') line++;
      i++;
    }
    return 'end';
  };
  const template = start => {
    const at = line;
    const how = templateText();
    out.push({ kind: 'template', start, end: i, line: at });
    if (how === 'code') { stack.push(depth); depth = 0; last = 'o'; } else last = 'v';
  };
  while (i < n) {
    const c = code[i];
    if (c === '\n') { line++; i++; continue; }
    if (/\s/.test(c)) { i++; continue; }
    if (c === '/' && code[i + 1] === '/') {
      const start = i;
      while (i < n && code[i] !== '\n') i++;
      out.push({ kind: 'comment', start, end: i, line });
      continue;
    }
    if (c === '/' && code[i + 1] === '*') {
      const start = i, at = line, e = code.indexOf('*/', i + 2), stop = e < 0 ? n : e + 2;
      for (let k = i; k < stop; k++) if (code[k] === '\n') line++;
      i = stop;
      out.push({ kind: 'comment', start, end: i, line: at });
      continue;
    }
    if (c === '"' || c === "'") {
      const start = i, at = line;
      i++;
      while (i < n && code[i] !== c) { if (code[i] === '\\') i++; if (code[i] === '\n') line++; i++; }
      i++;
      out.push({ kind: 'string', start, end: i, line: at });
      last = 'v';
      continue;
    }
    if (c === '`') { const start = i; i++; template(start); continue; }
    if (c === '}' && depth === 0 && stack.length) { depth = stack.pop(); const start = i; i++; template(start); continue; }
    if (c === '/' && last !== 'v') {
      const start = i, at = line;
      let j = i + 1, inClass = false;
      while (j < n) {
        const d = code[j];
        if (d === '\\') { j += 2; continue; }
        if (d === '[') inClass = true;
        else if (d === ']') inClass = false;
        else if ((d === '/' && !inClass) || d === '\n') break;
        j++;
      }
      let k = j + 1;
      while (k < n && /[a-z]/.test(code[k])) k++;
      out.push({ kind: 'pattern', start, end: k, line: at, source: code.slice(i + 1, j), flags: code.slice(j + 1, k), closed: code[j] === '/' });
      i = k; last = 'v';
      continue;
    }
    if (/[A-Za-z_$0-9]/.test(c)) {
      const start = i;
      while (i < n && /[A-Za-z_$0-9]/.test(code[i])) i++;
      const text = code.slice(start, i);
      out.push({ kind: 'word', text, start, end: i, line });
      last = /^(return|typeof|case|in|of|delete|void|throw|new|else|do|instanceof|yield|await)$/.test(text) ? 'o' : 'v';
      continue;
    }
    if (c === '{') depth++;
    else if (c === '}') depth--;
    out.push({ kind: 'mark', text: c, start: i, end: i + 1, line });
    last = c === ')' || c === ']' || c === '}' ? 'v' : 'o';
    i++;
  }
  return out;
}

const scripts = [];
for (const file of fs.readdirSync(WEBUI).filter(f => /\.(html|js)$/.test(f)).sort()) {
  const text = fs.readFileSync(path.join(WEBUI, file), 'utf8');
  if (file.endsWith('.js')) { scripts.push({ file, code: text, line: 1 }); continue; }
  const re = /<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g;
  let m;
  while ((m = re.exec(text))) scripts.push({ file, code: m[1], line: text.slice(0, m.index + m[0].indexOf('>') + 1).split('\n').length });
}
for (const s of scripts) { s.tokens = tokens(s.code, s.line); s.code_tokens = s.tokens.filter(t => t.kind !== 'comment'); }

// the end of the bracket that opens at code token `from` ("(", "[" or "{")
function closing(toks, from) {
  const open = toks[from].text, close = { '(': ')', '[': ']', '{': '}' }[open];
  let depth = 0;
  for (let k = from; k < toks.length; k++) {
    if (toks[k].kind !== 'mark') continue;
    if (toks[k].text === open) depth++;
    else if (toks[k].text === close && --depth === 0) return k;
  }
  return -1;
}
// the source of `function name(...) {...}`, wherever it is in the pages
function functionSource(name) {
  for (const s of scripts) {
    const t = s.code_tokens;
    for (let k = 0; k + 2 < t.length; k++) {
      if (t[k].kind === 'word' && t[k].text === 'function' && t[k + 1].kind === 'word' && t[k + 1].text === name && t[k + 2].text === '(') {
        const params = closing(t, k + 2), body = closing(t, params + 1);
        if (params > 0 && body > 0 && t[params + 1].text === '{') return { file: s.file, line: t[k].line, source: s.code.slice(t[k].start, t[body].end), from: t[k].start, to: t[body].end, script: s };
      }
    }
  }
  return null;
}

// --- [found] ------------------------------------------------------------------------------
const patterns = [], unclosed = [];
for (const s of scripts) {
  for (const t of s.tokens) {
    if (t.kind !== 'pattern') continue;
    if (!t.closed) unclosed.push(`${s.file}:${t.line}`);
    patterns.push({ file: s.file, line: t.line, source: t.source, flags: t.flags });
  }
}
const files = [...new Set(scripts.map(s => s.file))];
check(`[found] the pages' own scripts were read: ${patterns.length} patterns in ${scripts.length} scripts of ${files.length} files`,
  patterns.length >= 60 && scripts.length >= 3, files.join(', '));
const broken = patterns.filter(p => { try { new RegExp(p.source, p.flags); return false; } catch (_) { return true; } }).map(p => `${p.file}:${p.line} /${p.source.slice(0, 60)}/${p.flags}`);
check('[found] everything read as a pattern is one (each compiles, and ends on its own line)', !broken.length && !unclosed.length, [...broken, ...unclosed].join('; '));
// The usual places a pattern is written: each must have been read as one (and not as a division).
const missed = [];
let usual = 0;
for (const s of scripts) {
  const starts = new Set(s.tokens.filter(t => t.kind === 'pattern').map(t => t.start));
  const ends = new Set(s.tokens.filter(t => t.kind === 'pattern').map(t => t.end));
  const inside = pos => s.tokens.some(t => (t.kind === 'comment' || t.kind === 'string' || t.kind === 'template') && t.start <= pos && pos < t.end);
  let m;
  const given = /\.(?:replace|replaceAll|split|match|matchAll|search)\(\s*(\/)(?![/*])/g;
  while ((m = given.exec(s.code))) {
    const pos = m.index + m[0].length - 1;
    if (inside(pos)) continue;
    usual++;
    if (!starts.has(pos)) missed.push(`${s.file}:${s.line + s.code.slice(0, pos).split('\n').length - 1} ${s.code.slice(pos, pos + 40)}`);
  }
  const asked = /\/[a-z]*(\.(?:test|exec)\()/g;
  while ((m = asked.exec(s.code))) {
    const pos = m.index + m[0].length - m[1].length;
    if (inside(pos - 1)) continue;
    usual++;
    if (!ends.has(pos)) missed.push(`${s.file}:${s.line + s.code.slice(0, pos).split('\n').length - 1} ${s.code.slice(Math.max(0, pos - 40), pos)}`);
  }
}
check(`[found] each pattern written where one usually is (.replace(/.../), /.../.test( and the like: ${usual} places) was read as a pattern`, usual > 40 && !missed.length, missed.join('; '));

// Patterns put together while the page runs. Each is known here, with what it is made from.
const builtSites = [];
for (const s of scripts) {
  const t = s.code_tokens;
  for (let k = 0; k + 2 < t.length; k++) {
    if (t[k].kind === 'word' && t[k].text === 'new' && t[k + 1].text === 'RegExp' && t[k + 2].text === '(') {
      const end = closing(t, k + 2);
      builtSites.push({ file: s.file, line: t[k].line, start: t[k].start, expr: s.code.slice(t[k].start, t[end].end), script: s });
    }
  }
}
const wd = functionSource('withoutDataset');
const KNOWN = [
  { name: 'CODE_ASK (which questions are offered the stronger model)', begins: "new RegExp('\\\\b(' + [", params: [], args: [] },
  { name: "a deleted report's links", begins: "new RegExp('/reports/' + Number(id) + ", params: ['id'], args: [[1], [0], [-5], [1.5], [NaN], ['7'], [1e21], [Infinity]] },
];
const built = [], unknown = [];
for (const site of builtSites) {
  if (wd && site.script === wd.script && site.start >= wd.from && site.start < wd.to) continue;     // checked with its function below
  const known = KNOWN.find(k => site.expr.startsWith(k.begins));
  if (known) built.push({ name: known.name, expr: site.expr, params: known.params, args: known.args });
  else unknown.push(`${site.file}:${site.line} ${site.expr.slice(0, 70)}`);
}
check(`[found] every pattern put together while the page runs is one this suite knows (${builtSites.length} places)`,
  !unknown.length && built.length === KNOWN.length, unknown.join('; ') || `known ones found: ${built.length} of ${KNOWN.length}`);
// withoutDataset builds its patterns from the dataset's name and runs them on a report's
// title, which is as long as a model cares to make it: so it must turn a long title away first.
const guard = wd && /if \(!t \|\| !ds \|\| t\.length > (\d+)\) return t;/.exec(wd.source);
check("[found] a report's title is only matched against the dataset's name when it is short (at most 300 characters)",
  !!guard && Number(guard[1]) <= 300 && guard.index < wd.source.indexOf('new RegExp('), wd ? (guard ? guard[0] : 'no such line in withoutDataset') : 'withoutDataset was not found');

// --- [same] -------------------------------------------------------------------------------
const HELPERS = ['endTrim', 'startTrim', 'around', 'oneLine', 'noTags', 'noLinks'];
const helperSources = HELPERS.map(functionSource);
check(`[same] the pages' stand-ins for a pattern are there (${HELPERS.join(', ')})`, helperSources.every(Boolean), HELPERS.filter((_, i) => !helperSources[i]).join(', '));
const helperText = helperSources.filter(Boolean).map(h => h.source).join('\n');
const api = helperSources.every(Boolean) ? new Function(`${helperText}\nreturn { ${HELPERS.join(', ')} };`)() : null;

// made-up texts: the same ones every run
function generator(seed) {
  let a = seed >>> 0;
  return n => {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return Math.floor((((t ^ (t >>> 14)) >>> 0) / 4294967296) * n);
  };
}
const ALPHA = [' ', '  ', '\n', '\t', '\r\n', '\u00a0', '\u2028', ':', '.', ',', ';', '-', "'", 'a', 'B', '1', '?', '!', '\u2013', '/', '[', ']', '(', ')', '](', '<', '>', '</', '<a', '<!', '$', '%', '+', 'e', ' and', ' the', ' of', 'x', '\u0416', '\ufeff', '\u2192', '\u2190', '\ufe0f'];
function madeUp(count, seed) {
  const pick = generator(seed), out = [];
  for (let i = 0; i < count; i++) {
    const how = pick(3);
    let s = '';
    if (how === 0) { for (let k = pick(13); k > 0; k--) s += ALPHA[pick(ALPHA.length)]; }
    else if (how === 1) { const few = [ALPHA[pick(ALPHA.length)], ALPHA[pick(ALPHA.length)], ALPHA[pick(ALPHA.length)], ALPHA[pick(ALPHA.length)]]; for (let k = pick(16); k > 0; k--) s += few[pick(4)]; }
    else { for (let k = 1 + pick(4); k > 0; k--) s += ALPHA[pick(ALPHA.length)].repeat(1 + pick(5)); }
    out.push(s);
  }
  return out;
}
const TEXTS = madeUp(60000, 20261217);
check('[same] the made-up texts are varied (so "the same on all of them" means something)', new Set(TEXTS).size > 40000 && ALPHA.every(a => TEXTS.some(t => t.includes(a))), `${new Set(TEXTS).size} different texts of ${TEXTS.length}`);
function same(name, was, now) {
  let eg = null, differ = 0;
  for (const s of TEXTS) { const a = was(s), b = now(s); if (a !== b) { differ++; eg = eg || [s, a, b]; } }
  check(`[same] ${name}`, !differ, differ ? `${differ} of ${TEXTS.length} differ, e.g. ${JSON.stringify(eg)}` : `${TEXTS.length} texts`);
}
if (api) {
  // the kinds of character the pages ask endTrim and startTrim to take off: each must be a
  // pattern for ONE character (the functions test one at a time), and is checked as written
  const kinds = { endTrim: new Set(), startTrim: new Set() }, odd = [];
  for (const s of scripts) {
    const t = s.code_tokens;
    for (let k = 2; k < t.length - 1; k++) {
      if (t[k].kind !== 'pattern' || t[k - 1].text !== ',' || t[k + 1].text !== ')') continue;
      let depth = 0, open = -1;
      for (let b = k - 1; b >= 0; b--) {
        if (t[b].kind !== 'mark') continue;
        if (t[b].text === ')') depth++;
        else if (t[b].text === '(') { if (depth === 0) { open = b; break; } depth--; }
      }
      const callee = open > 0 ? t[open - 1].text : '';
      if (callee !== 'endTrim' && callee !== 'startTrim') continue;
      if (t[k].flags || !/^(?:\[(?:\\.|[^\]\\])+\]|\\[a-zA-Z]|\\?[^\\])$/.test(t[k].source)) odd.push(`${s.file}:${t[k].line} /${t[k].source}/${t[k].flags}`);
      kinds[callee].add(t[k].source);
    }
  }
  check(`[same] endTrim and startTrim are only asked for one kind of character at a time (${kinds.endTrim.size + kinds.startTrim.size} kinds in the pages)`,
    !odd.length && kinds.endTrim.size >= 3 && kinds.startTrim.size >= 1, odd.join('; '));
  for (const kind of kinds.endTrim) same(`endTrim(s, /${kind}/) is s.replace(/${kind}+$/, '')`, s => s.replace(new RegExp(`(?:${kind})+$`), ''), s => api.endTrim(s, new RegExp(kind)));
  for (const kind of kinds.startTrim) same(`startTrim(s, /${kind}/) is s.replace(/^${kind}+/, '')`, s => s.replace(new RegExp(`^(?:${kind})+`), ''), s => api.startTrim(s, new RegExp(kind)));
  same("around(s, ':', ' - ') is s.replace(/\\s*:\\s*/g, ' - ')", s => s.replace(/\s*:\s*/g, ' - '), s => api.around(s, ':', ' - '));
  same("around(s, ',', '|') is s.replace(/\\s*,\\s*/g, '|')", s => s.replace(/\s*,\s*/g, '|'), s => api.around(s, ',', '|'));
  same("oneLine(s) is s.replace(/\\s*\\n\\s*/g, ' ')", s => s.replace(/\s*\n\s*/g, ' '), s => api.oneLine(s));
  same("noTags(s) is s.replace(/<\\/?[a-z!][^>]*>/gi, '')", s => s.replace(/<\/?[a-z!][^>]*>/gi, ''), s => api.noTags(s));
  same("noLinks(s) is s.replace(/\\[([^\\]]+)\\]\\([^)]*\\)/g, '$1')", s => s.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1'), s => api.noLinks(s));
  same('trimEnd() is replace(/\\s+$/, \'\') (the code tool\'s output)', s => s.replace(/\s+$/, ''), s => s.trimEnd());
  // an arrow in a report's text becomes a word, with the spaces around it: as the pattern did it
  const arrows = (s, arrow, to) => (s.includes(arrow) ? api.around(s.split(arrow + '\ufe0f').join(arrow), arrow, to) : s);
  same("an arrow and the spaces around it become ' to ' as with s.replace(/\\s*\\u2192\\ufe0f?\\s*/g, ' to ')", s => s.replace(/\s*\u2192\ufe0f?\s*/g, ' to '), s => arrows(s, '\u2192', ' to '));
  const plainSrc = functionSource('plain');
  check("[same] and that is how the page's plain() does it (around(), for each arrow)",
    !!plainSrc && plainSrc.source.includes("ARROWS.forEach(([arrow, to]) => { if (s.includes(arrow)) s = around(s.split(arrow + '\\ufe0f').join(arrow), arrow, to); });"), plainSrc ? '' : 'plain() was not found');
  // rewritten in place, to the same language: checked against the pattern each one was
  const was1 = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i, was2 = /^[-+<>~≤≥]?\s*[$€£]?\s*[\d.,]+\s*%?$/;
  const now1 = patterns.find(p => p.source.startsWith('^[-+]?(\\d+(?:\\.\\d*)?|\\.\\d+)(e'));
  const now2 = patterns.find(p => p.source.startsWith('^[-+<>~≤≥]?\\s*(?:[$€£]\\s*)?'));
  const NUMBERS = (() => { const pick = generator(7), parts = ['1', '22', '.', '.', 'e', 'E', '+', '-', ' ', '  ', '$', '€', '%', ',', '<', '~', '0', 'x'], out = []; for (let i = 0; i < 60000; i++) { let s = ''; for (let k = pick(9); k > 0; k--) s += parts[pick(parts.length)]; out.push(s); } return out; })();
  const differs = (a, b, texts = NUMBERS) => texts.filter(s => a.test(s) !== b.test(s)).slice(0, 3);
  check("[same] a chart's number is read as before (the pattern has one run of digits where it had two side by side)", !!now1 && !differs(was1, new RegExp(now1.source, now1.flags)).length, now1 ? JSON.stringify(differs(was1, new RegExp(now1.source, now1.flags))) : 'the pattern was not found in the page');
  // chart labels that are steps on a scale ("Under 18", "18 to 39", "65 and over")
  const was3 = /^\s*(?:(?:[<>≤≥]=?|under|below|over|above|less than|more than|fewer than|at least|at most|up to)\s*)?\d[\d,.]*\s*(?:(?:-|–|to)\s*\d[\d,.]*)?\s*(?:\+|years?|yrs?|y|months?|mo|days?|d|%)?\s*(?:(?:and|or)\s+(?:over|older|above|more|up|under|younger|less|below))?\s*$/i;
  const now3 = patterns.find(p => p.source.startsWith('^\\s*(?:(?:[<>≤≥]=?|under|below'));
  const LABELS = (() => {
    const pick = generator(11), parts = ['1', '18', '39', '65', ' ', ' ', '  ', '-', '–', 'to', ' to ', '+', 'years', 'yrs', 'y', 'mo', 'd', '%', 'and', 'or', ' and over', ' or older', 'under', 'Under ', 'at least ', '<', '>=', '≥', ',', '.', 'x', 'months', ' and ', 'over', 'up'], out = [];
    for (let i = 0; i < 120000; i++) { let s = ''; for (let k = pick(8); k > 0; k--) s += parts[pick(parts.length)]; out.push(s); }
    return out;
  })();
  const yes = now3 ? LABELS.filter(s => was3.test(s)).length : 0;
  check('[same] a chart label is told to be a step on a scale as before (each optional part now takes the spaces in front of it)',
    !!now3 && yes > 2000 && !differs(was3, new RegExp(now3.source, now3.flags), LABELS).length,
    now3 ? `${yes} of ${LABELS.length} made-up labels are steps, for both; differ: ${JSON.stringify(differs(was3, new RegExp(now3.source, now3.flags), LABELS))}` : 'the pattern was not found in the page');
  check("[same] a report table's number column is told as before", !!now2 && !differs(was2, new RegExp(now2.source, now2.flags)).length, now2 ? JSON.stringify(differs(was2, new RegExp(now2.source, now2.flags))) : 'the pattern was not found in the page');
}

// --- [time] -------------------------------------------------------------------------------
const titleFor = functionSource('titleFor');
const PAGE = {
  helpers: helperText,
  helperNames: HELPERS.filter((_, i) => helperSources[i]),
  helperCalls: !api ? [] : [                                  // (a version of the pages from before them has none to time)
    { call: 'endTrim(s, /[\\s,;:.]/)' }, { call: 'endTrim(s, /[.?!]/)' }, { call: 'startTrim(s, /[.\\s-]/)' },
    { call: "around(s, ':', ' - ')" }, { call: 'oneLine(s)' }, { call: 'noTags(s)' }, { call: 'noLinks(s)' },
  ],
  built,
  functions: [
    wd && { name: 'withoutDataset', source: wd.source, settings: ['Synthea 300', 'a', '1', '(a.b)*', 'a b c d e f g h'].map(n => ({ DATASET: true, DATASET_NAME: n })) },
    titleFor && { name: 'titleFor', source: titleFor.source },
  ].filter(Boolean),
};
const core = fs.readFileSync(path.join(HERE, 'page_patterns_time.js'), 'utf8');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'page-patterns-'));
const input = path.join(dir, 'run.js');
fs.writeFileSync(input, `var PATTERNS = ${JSON.stringify(patterns)};\nvar LONGEST = ${LONGEST};\nvar LIMIT = ${LIMIT};\nvar PAGE = ${JSON.stringify(PAGE)};\n${core}`);
if (process.env.PAGE_PATTERNS_INPUT) { fs.copyFileSync(input, process.env.PAGE_PATTERNS_INPUT); console.log(`the engines' input was also written to ${process.env.PAGE_PATTERNS_INPUT}`); }
const JSC = [process.env.JSC, '/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc', '/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc'].find(p => p && fs.existsSync(p));
const engines = process.env.PAGE_PATTERNS_INPUT_ONLY ? [] : [{ name: "node's engine (Chrome, Edge, Firefox)", cmd: process.execPath }];
if (process.env.PAGE_PATTERNS_INPUT_ONLY) note('only the input was written: nothing was timed');
else if (JSC) engines.push({ name: "Safari's engine (jsc)", cmd: JSC });
else note("Safari's pattern engine is not on this machine (it comes with macOS): the patterns were timed in node's only");
for (const engine of engines) {
  const ran = spawnSync(engine.cmd, [input], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, timeout: 1500 * 1000 });
  const lines = (ran.stdout || '').split('\n').filter(l => l.startsWith('{')).map(l => { try { return JSON.parse(l); } catch (_) { return null; } }).filter(Boolean);
  const done = lines.find(l => l.kind === 'done'), counted = lines.find(l => l.kind === 'patterns'), checker = lines.find(l => l.kind === 'checker');
  const slow = lines.filter(l => l.kind === 'slow'), bad = lines.filter(l => l.kind === 'uncompiled');
  check(`[time] ${engine.name}: the timing ran to its end`, !!done && ran.status === 0,
    done ? `${done.texts} texts in ${done.secs.toFixed(0)} s` : `exit ${ran.status}${ran.error ? ' ' + ran.error.message : ''} ${(ran.stderr || '').slice(-600)}`);
  if (!done) continue;
  const where = l => `${l.what}: ${l.secs.toFixed(2)} s at ${l.size} characters, ${l.text}`;
  const pagePatterns = slow.filter(l => /^[a-z-]+\.(html|js):\d+/.test(l.what)), others = slow.filter(l => !pagePatterns.includes(l));
  check(`[time] ${engine.name}: every pattern in the pages reads the longest text (${LONGEST} characters) in under ${LIMIT} s, however it is used (${counted ? counted.count : '?'} patterns)`,
    !!counted && !pagePatterns.length && !bad.length, [...pagePatterns.map(where), ...bad.map(b => `${b.file}:${b.line} does not compile here: ${b.error}`)].join('\n      '));
  check(`[time] ${engine.name}: so do the pages' stand-ins for a pattern, the patterns put together while the page runs, and a report's title against the dataset's name`,
    !others.length, others.map(where).join('\n      '));
  check(`[time] ${engine.name}: the checker itself catches a careless pattern of each kind when one is planted (${checker ? checker.planted : '?'} kinds), and passes a careful one (${checker ? checker.careful : '?'} kinds)`,
    !!checker && !checker.missed.length && !checker.wrong.length, checker ? `not caught: ${JSON.stringify(checker.missed)}; wrongly caught: ${JSON.stringify(checker.wrong)}` : 'no result');
}
try { fs.rmSync(dir, { recursive: true, force: true }); } catch (_) {}
if (VERBOSE) for (const p of patterns) console.log(`      ${p.file}:${p.line}  /${p.source}/${p.flags}`);

console.log(`\n${fails.length ? fails.length + ' FAILED: ' + fails.join(', ') : 'ALL PASS'}${notes.length ? `  (${notes.length} note(s))` : ''}`);
process.exit(fails.length ? 1 : 0);
