// The timing half of tests/page_patterns.mjs, written so that any JavaScript engine can run it:
// node (the pattern engine of Chrome, Edge and Firefox) and jsc (Safari's). page_patterns.mjs
// puts the pages' patterns in front of this text (PATTERNS, LONGEST, LIMIT, PAGE) and runs
// the result once in each engine it finds. One JSON object is written per line.
(function () {
  'use strict';
  var say = (typeof console !== 'undefined' && console.log) ? function (s) { console.log(s); } : print;
  var clock = (typeof performance !== 'undefined' && performance.now) ? function () { return performance.now() / 1000; }
    : (typeof preciseTime === 'function' ? preciseTime : function () { return Date.now() / 1000; });

  // A letter no pattern of the pages names. It ends a run (so a pattern anchored at the end
  // cannot simply match), and it makes the text a two-byte one: an engine may give up at once
  // on a one-byte text when the pattern needs a character outside Latin-1, and so hide a
  // pattern that is slow on every answer that holds one arrow or one accented name.
  var OTHER = '\u0416';
  var ATOMS = [' ', '\n', '\t', 'a', '1', '*', '_', '`', '[', ']', '(', ')', '<', '>', '|', '-', '#', '.', ':', '/', '\\', '"', "'", '=', '!', '$', '&', ',', ';', '@', '~', '+', '{', '}', '?', '%',
    'a ', ' a', '* ', '| ', '- ', '# ', '> ', '1. ', '[a](', '](', '<a ', '</', '**a', '__a', '`a', '\n\n', ' \n', '\n ', 'a\n', '|a', '| a |', '- a\n', '[a]', '![a](', 'a.b@', 'http://a', 'a:', '<!--', '&amp', '$a', '\\(', '[^', '1,', '$1', '1.', '.1', '1e', '\u2192', ' \u2192'];
  var PAIR = [' ', '\n', 'a', '1', '.', ',', '-', '*', '[', ']', '(', ')', '<', '>', '|', '`', '#', ':', '/', '"'];
  var SIZES = [12, 14, 16, 18, 20, 22, 24, 28, 32, 40, 48, 64, 96, 128, 200, 300, 400, 1000, 4000, 16000, 64000, LONGEST]
    .filter(function (n, i, all) { return n <= LONGEST && all.indexOf(n) === i; });
  var PAIR_SIZES = [24, 32, 48, 2000, 20000].filter(function (n) { return n <= LONGEST; });
  var PAIR_MORE = [64000, LONGEST].filter(function (n, i, all) { return n > 20000 && n <= LONGEST && all.indexOf(n) === i; });
  var WRAPS = [
    function (x) { return x; },
    function (x) { return x + OTHER; },
    function (x) { return OTHER + x + '!'; },
    function (x) { return 'a' + x + '\u0000'; },
  ];
  var SCREEN = LIMIT * (20000 / LONGEST) * (20000 / LONGEST);
  var texts = 0;

  function run(unit, size) { return unit.repeat(Math.ceil(size / unit.length)).slice(0, size); }

  // The literal text a match of this pattern could begin with, read off its source (crudely):
  // repeated, it is the text most likely to send the pattern back over the same ground.
  function heads(src) {
    var out = [], lit = '';
    for (var i = 0; i < src.length && lit.length < 4; i++) {
      var c = src[i];
      if (c === '\\' && i + 1 < src.length) {
        var d = src[++i];
        if (/[\W_]/.test(d)) lit += d; else if (d === 'n') lit += '\n'; else if (d === 's') lit += ' '; else if (d === 'd') lit += '1';
        else if (d === 'w') lit += 'a'; else if (d === 't') lit += '\t'; else break;
        continue;
      }
      if (c === '^' && i === 0) continue;
      if (c === '(') { if (src[i + 1] === '?') { i += 2; if (src[i] === '<') while (i < src.length && src[i] !== '>') i++; } continue; }
      if (/[.*+?[\]{}|)$]/.test(c)) break;
      lit += c;
    }
    if (lit) [lit, lit + 'a', lit + ' ', lit + 'a ', lit + '\n'].forEach(function (h) { if (out.indexOf(h) < 0 && ATOMS.indexOf(h) < 0) out.push(h); });
    return out;
  }

  // Every way a page uses a pattern; the slowest is what counts. What is timed is the
  // matching, so each use stops after MATCHES matches: a text that matches at every other
  // character costs time in the pieces put together, which grows only with its length.
  var MATCHES = 2000;
  var STOP = {};
  function patternUse(re) {
    var seen = 0;
    function count() { if (++seen > MATCHES) throw STOP; return ''; }
    return function (s) {
      var worst = 0, t0;
      t0 = clock(); re.lastIndex = 0; re.test(s); worst = Math.max(worst, clock() - t0);
      re.lastIndex = 0; seen = 0;
      if (worst > LIMIT) return worst;                       // slow already: no need to wait for the other uses
      t0 = clock(); try { s.replace(re, count); } catch (e) { if (e !== STOP) throw e; } worst = Math.max(worst, clock() - t0);
      re.lastIndex = 0;
      if (worst > LIMIT) return worst;
      t0 = clock(); s.split(re, MATCHES); worst = Math.max(worst, clock() - t0);
      re.lastIndex = 0;
      return worst;
    };
  }
  function callUse(fn) { return function (s) { var t0 = clock(); fn(s); return clock() - t0; }; }

  // One text: how long `use` takes on it. Just over the limit, the best of three (a pause of
  // the machine's is not the pattern's doing); far over it, once is enough.
  function timed(use, s) {
    texts++;
    var secs = use(s);
    if (secs > LIMIT && secs < 2 * LIMIT) secs = Math.min(secs, use(s), use(s));
    return secs;
  }

  // Up a ladder of sizes, to the first text `use` takes over LIMIT seconds on. A pattern cannot
  // be stopped once it has started, so a step is never larger than is safe for the way the time has
  // been growing: a pattern that reads a text again and again is caught within seconds, not hours.
  // `make(size)` is the text; `enough(size, secs)` may end the climb early (true).
  function climb(use, make, sizes, enough) {
    var k = 0, size, lastSize = 0, last = 0, prevSize = 0, prev = 0, secs, reach, power;
    while (k < sizes.length) {
      size = sizes[k];
      // how the time has grown over the last step (as a power of the length), and no less
      // than the fourth power; from it, how far the next step can go and stay near the limit
      power = prev > 0.001 && last > prev && lastSize > prevSize ? Math.max(4, Math.log(last / prev) / Math.log(lastSize / prevSize)) : 4;
      reach = last > 0 ? lastSize * Math.pow(4 * LIMIT / last, 1 / power) : Infinity;
      if (lastSize && size > reach) size = Math.max(lastSize + 1, Math.floor(reach)); else k++;
      secs = timed(use, make(size));
      if (secs > LIMIT) return { secs: secs, size: size };
      if (enough && enough(size, secs)) return null;
      prevSize = lastSize; prev = last; lastSize = size; last = secs;
    }
    return null;
  }

  // The first text, of those made to be slow, that `use` takes over LIMIT seconds on; null
  // when there is none up to LONGEST characters. `extra` are more units to repeat.
  function slowOn(use, extra) {
    var units = ATOMS.concat(extra || []), u, w, found;
    for (u = 0; u < units.length; u++) {
      for (w = 0; w < WRAPS.length; w++) {
        found = climb(use, (function (unit, wrap) { return function (size) { return wrap(run(unit, size)); }; })(units[u], WRAPS[w]), SIZES);
        if (found) { found.text = 'runs of ' + JSON.stringify(units[u]) + (w ? ' (ended, form ' + w + ')' : ''); return found; }
      }
    }
    // two characters: in turn, and one run after the other. Growing with the square of the
    // length, a text of 20,000 takes a hundredth of what the longest one does: under that
    // (SCREEN), the longest one is within the limit, and the climb ends there.
    var a, b, form;
    var screened = function (size, secs) { return size === 20000 && (secs <= SCREEN || Math.min(use(lastText), use(lastText)) <= SCREEN); };
    var lastText = '';
    for (a = 0; a < PAIR.length; a++) {
      for (b = 0; b < PAIR.length; b++) {
        if (a === b) continue;
        for (form = 0; form < 2; form++) {
          found = climb(use, (function (x, y, f) {
            return function (size) { lastText = (f === 0 ? run(x + y, size) : run(x, size >> 1) + run(y, size - (size >> 1))) + OTHER; return lastText; };
          })(PAIR[a], PAIR[b], form), PAIR_SIZES.concat(PAIR_MORE), screened);
          if (found) { found.text = JSON.stringify(PAIR[a]) + ' and ' + JSON.stringify(PAIR[b]) + (form ? ', one run after the other' : ', in turn'); return found; }
        }
      }
    }
    return null;
  }

  var started = clock();

  // 1. every pattern the pages hold
  var slow = [];
  PATTERNS.forEach(function (p) {
    var re;
    try { re = new RegExp(p.source, p.flags); } catch (e) { say(JSON.stringify({ kind: 'uncompiled', file: p.file, line: p.line, source: p.source, error: String(e) })); return; }
    var t0 = clock(), n0 = texts;
    var found = slowOn(patternUse(re), heads(p.source));
    if (found) { found.kind = 'slow'; found.what = p.file + ':' + p.line + '  /' + p.source.slice(0, 120) + '/' + p.flags; slow.push(found); say(JSON.stringify(found)); }
    if (typeof EACH !== 'undefined') say(JSON.stringify({ kind: 'each', what: p.file + ':' + p.line + ' /' + p.source.slice(0, 60) + '/' + p.flags, secs: clock() - t0, texts: texts - n0 }));
  });
  say(JSON.stringify({ kind: 'patterns', count: PATTERNS.length, slow: slow.length, texts: texts, secs: clock() - started }));

  // 2. the pages' own small functions that stand in for a pattern, and the patterns the pages
  //    put together when they run
  var before = texts, t1 = clock();
  var helperNames = PAGE.helperNames;
  var api = (0, eval)('(function () {' + PAGE.helpers + '\nreturn {' + helperNames.map(function (n) { return n + ': ' + n; }).join(', ') + '}; })()');
  PAGE.helperCalls.forEach(function (c) {
    var fn = (0, eval)('(function (api) { var ' + helperNames.map(function (n) { return n + ' = api.' + n; }).join(', ') + '; return function (s) { return ' + c.call + '; }; })')(api);
    var found = slowOn(callUse(fn));
    if (found) { found.kind = 'slow'; found.what = 'the page\'s ' + c.call; say(JSON.stringify(found)); }
  });
  PAGE.built.forEach(function (b) {
    var make = (0, eval)('(function (' + (b.params || []).join(', ') + ') { return ' + b.expr + '; })');
    (b.args && b.args.length ? b.args : [[]]).forEach(function (args) {
      var re;
      try { re = make.apply(null, args); } catch (e) { say(JSON.stringify({ kind: 'uncompiled', file: b.name, line: 0, source: b.expr.slice(0, 80), error: String(e) })); return; }
      var found = slowOn(patternUse(re), heads(re.source));
      if (found) { found.kind = 'slow'; found.what = b.name + '  /' + re.source.slice(0, 120) + '/' + re.flags; say(JSON.stringify(found)); }
    });
  });
  PAGE.functions.forEach(function (f) {
    (f.settings && f.settings.length ? f.settings : [{}]).forEach(function (setting) {
      var names = Object.keys(setting);
      var fn = (0, eval)('(function (' + names.join(', ') + ') {' + PAGE.helpers + '\n' + f.source + '\nreturn ' + f.name + '; })').apply(null, names.map(function (n) { return setting[n]; }));
      var found = slowOn(callUse(fn));
      if (found) { found.kind = 'slow'; found.what = 'the page\'s ' + f.name + '() with ' + JSON.stringify(setting); say(JSON.stringify(found)); }
    });
  });
  say(JSON.stringify({ kind: 'built', texts: texts - before, secs: clock() - t1 }));

  // 3. the checker itself: a careless pattern of each kind is caught, a careful one is not
  var planted = {
    'reads on from every start': '\\s*\\n', 'a choice inside a repeat': '(a|aa)+$', 'a repeat inside a repeat': '(\\w+\\s?)*$',
    'two runs side by side': '^\\d+\\.?\\d*$', 'a tag with no end': '<\\/?[a-z!][^>]*>', "a link's words": '\\[([^\\]]+)\\]\\(',
    'a character outside Latin-1': '\\s*\\u2192\\s*', 'a run before the end': '[.?!]+$',
  };
  var missed = Object.keys(planted).filter(function (name) { var re = new RegExp(planted[name], 'g'); return !slowOn(patternUse(re), heads(planted[name])); });
  var careful = { 'from the start only': '^\\s*\\d{4}\\s*$', 'one run': '\\s+', 'a word': '\\breports?\\b', 'one character': '[.?!]', 'a tag that ends at the next one': '<\\/?[a-z!][^<>]*>' };
  var wrong = Object.keys(careful).filter(function (name) { var re = new RegExp(careful[name], 'g'); return !!slowOn(patternUse(re), heads(careful[name])); });
  say(JSON.stringify({ kind: 'checker', planted: Object.keys(planted).length, missed: missed, careful: Object.keys(careful).length, wrong: wrong }));
  say(JSON.stringify({ kind: 'done', texts: texts, secs: clock() - started }));
})();
