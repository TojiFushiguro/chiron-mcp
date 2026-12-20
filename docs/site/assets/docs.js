// Ask docs: the page's behaviour. No libraries. Everything degrades to a readable page without it.
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* a private window: nothing is remembered */ } },
  };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ---------------------------------------------------------------- light and dark
  // light unless the reader picked dark here (remembered on this browser); the computer's own setting is not followed
  const isDark = () => root.dataset.theme === 'dark';
  $('.theme-toggle')?.addEventListener('click', () => {
    const next = isDark() ? 'light' : 'dark';
    root.dataset.theme = next;
    store.set('ask-docs-theme', next);
  });

  // ---------------------------------------------------------------- the search shortcut, as this computer writes it
  if (!/Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '')) $$('.search-key').forEach(k => { k.textContent = 'Ctrl K'; });

  // ---------------------------------------------------------------- what is open on top of the page
  const scrim = $('.scrim'), searchEl = $('.search'), zoomEl = $('.zoom'), navBtn = $('.nav-toggle');
  let lastFocus = null;
  function closeAll() {
    document.body.classList.remove('nav-open');
    navBtn?.setAttribute('aria-expanded', 'false');
    if (searchEl) searchEl.hidden = true;
    if (zoomEl) zoomEl.hidden = true;
    if (scrim) scrim.hidden = true;
    document.documentElement.classList.remove('covered');
    // back to where the reader was, without scrolling there (a search result may just have moved the page)
    if (lastFocus) { try { lastFocus.focus({ preventScroll: true }); } catch (_) { /* gone */ } lastFocus = null; }
  }
  // the dim layer goes over the page, and the page behind it stops scrolling until closeAll()
  function cover() { lastFocus = document.activeElement; if (scrim) scrim.hidden = false; document.documentElement.classList.add('covered'); }
  scrim?.addEventListener('click', closeAll);
  searchEl?.addEventListener('click', e => { if (e.target === searchEl) closeAll(); });
  navBtn?.addEventListener('click', () => {
    if (document.body.classList.contains('nav-open')) return closeAll();
    cover(); document.body.classList.add('nav-open'); navBtn.setAttribute('aria-expanded', 'true');
  });
  $$('.side a').forEach(a => a.addEventListener('click', () => { if (document.body.classList.contains('nav-open')) closeAll(); }));

  // ---------------------------------------------------------------- on this page
  const tocLinks = $$('.toc a');
  if (tocLinks.length) {
    const heads = tocLinks.map(a => document.getElementById(decodeURIComponent(a.hash.slice(1)))).filter(Boolean);
    let ticking = false;
    const mark = () => {
      ticking = false;
      const shown = heads.filter(h => h.getClientRects().length);
      let current = shown[0];
      for (const h of shown) { if (h.getBoundingClientRect().top <= 110) current = h; else break; }
      if (shown.length && window.scrollY > 0 && window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) current = shown[shown.length - 1];
      tocLinks.forEach(a => a.classList.toggle('active', !!current && a.hash === '#' + current.id));
    };
    addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(mark); } }, { passive: true });
    mark();
  }
  const here = $('.side a[aria-current="page"]');
  if (here && here.scrollIntoView) { try { here.scrollIntoView({ block: 'nearest' }); } catch (_) { /* old browser */ } }

  // ---------------------------------------------------------------- copy
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* fall through */ }
    try {
      const t = document.createElement('textarea');
      t.value = text; t.setAttribute('readonly', ''); t.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.appendChild(t); t.select();
      const ok = document.execCommand('copy'); t.remove(); return ok;
    } catch (_) { return false; }
  }
  // a button says it worked for a moment: its words change (the code blocks' buttons keep their icon)
  function flash(btn, ok, label) {
    const words = $('.label', btn) || btn;
    const was = btn.dataset.label || words.textContent;
    btn.dataset.label = was;
    words.textContent = ok ? (label || 'Copied') : 'Select and copy';
    btn.classList.toggle('done', ok);
    clearTimeout(btn._t);
    btn._t = setTimeout(() => { words.textContent = was; btn.classList.remove('done'); }, 1600);
  }
  $$('.code .copy').forEach(btn => btn.addEventListener('click', async () => {
    const code = $('pre code', btn.closest('.code'));
    flash(btn, await copyText(code ? code.textContent : ''));
  }));

  // ---------------------------------------------------------------- tabs (a choice is remembered and shared by its group)
  function pick(group, key) {
    $$('.tabs').filter(t => (t.dataset.group || '') === group).forEach(t => {
      const panels = $$(':scope > .tab-panel', t);
      if (!panels.some(p => p.dataset.tab === key)) return;
      panels.forEach(p => { p.hidden = p.dataset.tab !== key; });
      $$(':scope > .tab-list button', t).forEach(b => {
        const on = b.dataset.tab === key;
        b.setAttribute('aria-selected', on ? 'true' : 'false'); b.tabIndex = on ? 0 : -1;
      });
    });
  }
  $$('.tabs').forEach((t, n) => {
    const panels = $$(':scope > .tab-panel', t);
    if (panels.length < 2) return;
    const group = t.dataset.group || (t.dataset.group = 'tabs-' + n);
    const list = document.createElement('div');
    list.className = 'tab-list'; list.setAttribute('role', 'tablist');
    panels.forEach((p, i) => {
      const b = document.createElement('button');
      b.type = 'button'; b.setAttribute('role', 'tab'); b.dataset.tab = p.dataset.tab; b.textContent = p.dataset.label || p.dataset.tab;
      b.id = `tab-${n}-${i}`; p.setAttribute('role', 'tabpanel'); p.setAttribute('aria-labelledby', b.id);
      b.addEventListener('click', () => { pick(group, p.dataset.tab); store.set('ask-docs-tab:' + group, p.dataset.tab); });
      b.addEventListener('keydown', e => {
        if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
        const all = $$('button', list); const next = all[(all.indexOf(b) + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
        next.focus(); next.click();
      });
      list.appendChild(b);
    });
    t.insertBefore(list, panels[0]);
    t.classList.add('ready');
    const saved = store.get('ask-docs-tab:' + group);
    pick(group, panels.some(p => p.dataset.tab === saved) ? saved : panels[0].dataset.tab);
  });
  // a link to something inside a tab that is not showing: show that tab
  function reveal() {
    const id = decodeURIComponent(location.hash.slice(1));
    const target = id && document.getElementById(id);
    const panel = target && target.closest('.tab-panel');
    if (panel && panel.hidden) { pick(panel.closest('.tabs').dataset.group, panel.dataset.tab); target.scrollIntoView(); }
    const fold = target && target.closest('details');
    if (fold && !fold.open) { fold.open = true; target.scrollIntoView(); }
  }
  addEventListener('hashchange', reveal); reveal();

  // ---------------------------------------------------------------- checklists (kept in this browser only)
  $$('.checklist[data-checklist]').forEach(list => {
    const key = 'ask-docs-check:' + list.dataset.checklist;
    let state = {};
    try { state = JSON.parse(store.get(key) || '{}') || {}; } catch (_) { state = {}; }
    const boxes = $$('input[type="checkbox"]', list);
    const bar = document.querySelector(`.check-bar[data-for="${list.dataset.checklist}"]`);
    const show = () => {
      const done = boxes.filter(b => b.checked).length;
      if (!bar) return;
      const c = $('.count', bar), f = $('.fill', bar);
      if (c) c.textContent = `${done} of ${boxes.length} settled`;
      if (f) f.style.width = (boxes.length ? 100 * done / boxes.length : 0) + '%';
    };
    boxes.forEach(b => {
      b.checked = !!state[b.dataset.key];
      b.addEventListener('change', () => { state[b.dataset.key] = b.checked; store.set(key, JSON.stringify(state)); show(); });
    });
    $('button', bar || document.createElement('div'))?.addEventListener('click', async e => {
      const lines = boxes.map(b => `[${b.checked ? 'x' : ' '}] ${($('b', b.closest('label')) || {}).textContent || ''}`);
      flash(e.currentTarget, await copyText(lines.join('\n')));
    });
    show();
  });

  // ---------------------------------------------------------------- the changelog: a timeline
  const timeline = $('.timeline');
  if (timeline) {
    const months = $$('.cl-month', timeline);
    const releases = $$('.release', timeline);
    // the release being read: the last one whose top has passed the upper part of the window
    let following = false;
    const follow = () => {
      following = false;
      const shown = releases.filter(r => r.getClientRects().length);
      const line = Math.min(innerHeight * 0.4, 280);
      let current = shown[0];
      for (const r of shown) { if (r.getBoundingClientRect().top <= line) current = r; else break; }
      if (shown.length && scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 4) current = shown[shown.length - 1];
      releases.forEach(r => r.classList.toggle('is-current', r === current));
    };
    addEventListener('scroll', () => { if (!following) { following = true; requestAnimationFrame(follow); } }, { passive: true });
    addEventListener('resize', follow);
    follow();

    // show one kind of change: a release with none of that kind goes, and so does a month with no release left
    const filter = $('.cl-filter');
    if (filter) {
      filter.hidden = false;
      filter.addEventListener('click', e => {
        const b = e.target.closest('button[data-kind]');
        if (!b) return;
        const kind = b.dataset.kind;
        $$('button', filter).forEach(x => x.setAttribute('aria-pressed', x === b ? 'true' : 'false'));
        months.forEach(m => {
          let left = 0;
          $$('.release', m).forEach(r => {
            let kinds = 0;
            $$('.cl-kind', r).forEach(g => { g.hidden = kind !== 'all' && g.dataset.kind !== kind; if (!g.hidden) kinds++; });
            r.hidden = !kinds;
            if (kinds) left++;
          });
          m.hidden = !left;
          const count = $('.cl-month-count', m);
          if (count) count.textContent = left + (left === 1 ? ' update' : ' updates');
          const head = $('h2[id]', m);
          const link = head && $$('.toc a').find(a => a.hash === '#' + head.id);
          if (link) link.parentElement.hidden = !left;
        });
        dispatchEvent(new Event('scroll'));
      });
    }
  }

  // ---------------------------------------------------------------- a diagram at full size
  $$('.figure').forEach(fig => {
    const svg = $('svg.fig', fig), btn = $('.zoom-btn', fig);
    if (!svg || !btn || !zoomEl) return;
    btn.addEventListener('click', () => {
      const body = $('.zoom-body', zoomEl);
      body.innerHTML = '';
      body.appendChild(svg.cloneNode(true));
      zoomEl.setAttribute('aria-label', 'The diagram at full size');
      cover(); zoomEl.hidden = false; $('.zoom-close', zoomEl).focus();
    });
  });
  // a screenshot at full size: its size on the screen it was taken on, wider than the page
  $$('.shot').forEach(fig => {
    const img = $('img', fig), btn = $('.shot-zoom', fig);
    if (!img || !btn || !zoomEl) return;
    btn.addEventListener('click', () => {
      const body = $('.zoom-body', zoomEl), big = img.cloneNode(true);
      big.removeAttribute('loading');
      body.innerHTML = '';
      body.appendChild(big);
      zoomEl.setAttribute('aria-label', 'The picture at full size');
      cover(); zoomEl.hidden = false; $('.zoom-close', zoomEl).focus();
    });
  });
  $('.zoom-close')?.addEventListener('click', closeAll);

  // ---------------------------------------------------------------- a prompt to copy (the setup page's "Set up Ask with AI")
  // The button copies the code block inside its target. Where the clipboard refuses, the text opens
  // selected in a box, for Cmd+C or Ctrl+C.
  $$('.prompt-copy').forEach(btn => btn.addEventListener('click', async () => {
    const code = $(`${btn.dataset.copy} pre code`);
    const text = code ? code.textContent : '';
    if (!text) return;
    const ok = await copyText(text);
    flash(btn, ok);
    if (ok || !zoomEl) return;
    const body = $('.zoom-body', zoomEl), box = document.createElement('textarea'), hint = document.createElement('p');
    hint.className = 'copy-hint';
    hint.textContent = 'This browser did not let the page copy. The prompt is selected: press Ctrl+C, or \u2318C on a Mac.';
    box.className = 'copy-fallback'; box.readOnly = true; box.value = text;
    box.setAttribute('aria-label', 'The prompt');
    body.innerHTML = ''; body.append(hint, box);
    zoomEl.setAttribute('aria-label', 'The prompt');
    cover(); zoomEl.hidden = false; box.focus(); box.select(); box.scrollTop = 0;
  }));

  // ---------------------------------------------------------------- search
  const input = $('.search-field input'), results = $('.search-results');
  let index = null, loading = false, hits = [], sel = 0;
  function loadIndex() {
    if (index || loading) return;
    loading = true;
    const s = document.createElement('script');
    s.src = 'assets/search-index.js';
    s.onload = () => { index = window.ASK_DOCS_INDEX || []; run(); };
    s.onerror = () => { results.innerHTML = '<p class="search-none">The search index could not be loaded.</p>'; };
    document.head.appendChild(s);
  }
  function openSearch() {
    if (!searchEl || !searchEl.hidden) return;
    closeAll(); cover(); searchEl.hidden = false;
    loadIndex(); input.value = ''; run(); input.focus();
  }
  function words(q) { return q.toLowerCase().split(/\s+/).filter(Boolean); }
  function score(item, ws) {
    const h = (item.h || item.t).toLowerCase(), t = item.t.toLowerCase(), x = item.x.toLowerCase();
    let total = 0;
    for (const w of ws) {
      let s = 0;
      if (h.includes(w)) s += h.startsWith(w) ? 12 : 8;
      if (t.includes(w)) s += 3;
      const at = x.indexOf(w);
      if (at >= 0) s += 2 + (x.indexOf(w, at + w.length) >= 0 ? 1 : 0);
      if (!s) return 0;
      total += s;
    }
    return total + (item.a ? 0 : 1);
  }
  function snippet(text, ws) {
    const low = text.toLowerCase();
    let at = -1;
    for (const w of ws) { const i = low.indexOf(w); if (i >= 0 && (at < 0 || i < at)) at = i; }
    const start = Math.max(0, at - 60);
    let s = (start ? '…' : '') + text.slice(start, start + 190) + (start + 190 < text.length ? '…' : '');
    s = esc(s);
    for (const w of ws) s = s.replace(new RegExp('(' + w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'ig'), '<mark>$1</mark>');
    return s;
  }
  function run() {
    if (!index) { results.innerHTML = '<p class="search-none">Loading…</p>'; return; }
    const ws = words(input.value);
    if (!ws.length) {
      hits = index.filter(i => !i.a);
      results.innerHTML = hits.map((i, n) => `<a class="hit" role="option" href="${i.p}.html" aria-selected="${n === 0}"><span class="what">${esc(i.t)}</span><span class="snip">${esc(i.x.slice(0, 150))}</span></a>`).join('');
      sel = 0; return;
    }
    hits = index.map(i => [score(i, ws), i]).filter(p => p[0] > 0).sort((a, b) => b[0] - a[0]).slice(0, 14).map(p => p[1]);
    if (!hits.length) { results.innerHTML = `<p class="search-none">Nothing found for "${esc(input.value)}". Try one word, such as <b>model</b>, <b>names</b> or <b>remove</b>.</p>`; return; }
    sel = 0;
    results.innerHTML = hits.map((i, n) => `<a class="hit" role="option" href="${i.p}.html${i.a ? '#' + i.a : ''}" aria-selected="${n === 0}">` +
      `<span class="where">${esc(i.t)}</span><span class="what">${esc(i.h || i.t)}</span><span class="snip">${snippet(i.x, ws)}</span></a>`).join('');
  }
  function move(d) {
    const els = $$('.hit', results);
    if (!els.length) return;
    sel = (sel + d + els.length) % els.length;
    els.forEach((e, n) => e.setAttribute('aria-selected', n === sel ? 'true' : 'false'));
    els[sel].scrollIntoView({ block: 'nearest' });
  }
  input?.addEventListener('input', run);
  input?.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Enter') { const el = $$('.hit', results)[sel]; if (el) { e.preventDefault(); const to = el.getAttribute('href'); closeAll(); location.href = to; } }
  });
  results?.addEventListener('mousemove', e => {
    const el = e.target.closest('.hit'); if (!el || el.getAttribute('aria-selected') === 'true') return;
    const els = $$('.hit', results); const n = els.indexOf(el);
    if (n !== sel) { sel = n; els.forEach((x, i) => x.setAttribute('aria-selected', i === sel ? 'true' : 'false')); }
  });
  results?.addEventListener('click', e => { if (e.target.closest('.hit')) setTimeout(closeAll, 0); });
  $('.search-open')?.addEventListener('click', openSearch);
  addEventListener('keydown', e => {
    const typing = /^(input|textarea|select)$/i.test((e.target.tagName || '')) || e.target.isContentEditable;
    if (e.key === 'Escape') { closeAll(); return; }
    if ((e.key === 'k' || e.key === 'K') && (e.metaKey || e.ctrlKey)) { e.preventDefault(); openSearch(); return; }
    if (e.key === '/' && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); openSearch(); }
  });
})();
