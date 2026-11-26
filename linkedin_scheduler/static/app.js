(() => {
  'use strict';

  // =====================================================================
  // constants
  // =====================================================================
  const MAX = Number(document.body.dataset.maxChars) || 3000;
  const CSRF = document.querySelector('meta[name="csrf-token"]').content;
  const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif'];
  const MAX_IMAGE_BYTES = 10 * 1024 * 1024;
  const MAX_IMAGES = 9;
  const AUTOSAVE_KEY = 'ps-autosave-v1';
  const RING_C = 2 * Math.PI * 11;
  const PLACEHOLDER_RE = /\[[^\]\n]{1,80}\]/;

  const VIEWS = {
    compose: ['Compose', 'Write, preview and schedule a post.'],
    calendar: ['Calendar', 'Everything you have planned, at a glance.'],
    posts: ['Posts', 'Scheduled, published, and everything in between.'],
    drafts: ['Drafts', 'Ideas you saved for later.'],
    templates: ['Templates', 'Start fast with a ready-made structure.'],
    portfolio: ['Portfolio', 'Your portfolio website, the way visitors will see it.'],
  };

  const EMOJI = ['🎉', '🚀', '✅', '🎓', '📜', '🏆', '💡', '🔥', '🙏', '👏', '🙌', '🤝', '💼', '📈', '🎯', '✨',
    '💻', '🛠️', '📚', '🧠', '📌', '👉', '👇', '➡️', '🔹', '🔸', '⭐', '🌟', '💬', '📣', '🗓️', '📍',
    '😊', '😄', '🥳', '❤️', '💪', '🤔', '👀', '🌱', '1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '✍️', '🔗', '☕'];

  const STARTERS = [
    { emoji: '🎓', title: 'Certificate earned', sub: 'Finished a course or certification',
      text: "I'm happy to share that I've earned the [Certificate name] from [Platform or organisation]! 🎓\n\nOver the past [duration], I learned:\n• [Skill or topic 1]\n• [Skill or topic 2]\n• [Skill or topic 3]\n\nA big thank you to [mentor, instructor or team] for the guidance along the way.\n\nNext up: [what you're learning next] 🚀\n\n#[MainSkill] #LearningJourney" },
    { emoji: '💼', title: 'New internship or job', sub: 'Starting a new role',
      text: "I'm excited to share that I'm starting as a [Role] at [Company]! 💼\n\nI'll be working on [team, product or area], and I'm looking forward to learning from [who or what].\n\nThank you to [people who helped: professors, mentors, friends] for the support during the search.\n\n#NewBeginnings #[Industry]" },
    { emoji: '🚀', title: 'Project launch', sub: 'Show off something you built',
      text: "I just built [Project name], a [one-line description of what it does]. 🚀\n\nWhy I built it: [the problem it solves]\n\nWhat's inside:\n• [Tech or feature 1]\n• [Tech or feature 2]\n• [Tech or feature 3]\n\nThe hardest part was [challenge], and I learned [lesson].\n\nTry it or see the code: [link]\n\nFeedback welcome! 💬\n\n#[Tech] #BuildInPublic" },
    { emoji: '🏆', title: 'Hackathon or competition', sub: 'Share a result or experience',
      text: "Our team [Team name] [won / placed / took part] at [Event name]! 🏆\n\nIn [duration] we built [what you built], which [what it does].\n\nWhat I took away:\n1. [Lesson 1]\n2. [Lesson 2]\n3. [Lesson 3]\n\nHuge thanks to my teammates [names] and to [organisers] for a great event.\n\n#Hackathon #[Tech]" },
    { emoji: '🎤', title: 'Event or workshop', sub: 'Something you attended',
      text: "I attended [Event or workshop name] [by organiser] this week, and here are my key takeaways: 🎤\n\n• [Takeaway 1]\n• [Takeaway 2]\n• [Takeaway 3]\n\nMy favourite moment was [moment or talk].\n\nThanks [speakers or organisers] for putting it together!\n\n#[Topic] #Learning" },
    { emoji: '🔍', title: 'Open to opportunities', sub: 'Let people know you are looking',
      text: "I'm looking for [internship / full-time] roles in [field or role], starting [month or year]. 🔍\n\nA bit about me:\n• [Degree or year] at [College]\n• Skilled in [skill 1], [skill 2] and [skill 3]\n• Built [notable project] that [result]\n\nIf you know of a team that's hiring, or can point me to the right person, I'd really appreciate it. 🙏\n\n#OpenToWork #[Field]" },
    { emoji: '📚', title: 'Learning in public', sub: 'A weekly progress update',
      text: "Week [number] of learning [topic]: here's what I covered. 📚\n\n✅ [Thing learned 1]\n✅ [Thing learned 2]\n✅ [Thing learned 3]\n\nBiggest challenge: [challenge]\nWhat clicked: [insight]\n\nNext week: [plan]\n\n#100DaysOfCode #[Topic]" },
    { emoji: '🙏', title: 'Thank you post', sub: 'Appreciate people who helped',
      text: "A quick thank-you post. 🙏\n\n[Person or group] helped me [what they did], and it made a real difference: [impact].\n\n[One specific memory or lesson from them.]\n\nIf you have someone like this in your life, take a minute to thank them today.\n\n#Gratitude #[Topic]" },
  ];

  // =====================================================================
  // DOM
  // =====================================================================
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const els = {
    pageTitle: $('#page-title'), pageSub: $('#page-sub'), navItems: $$('.nav-item'), views: $$('.view'),
    themeBtn: $('#theme-btn'), newPostBtn: $('#new-post-btn'), banner: $('#banner'),
    publisherCard: $('#publisher-card'), accountAvatar: $('#account-avatar'), accountName: $('#account-name'),
    accountMeter: $('#account-meter'), accountSub: $('#account-sub'), loginBtn: $('#login-btn'),
    navCountPosts: $('#nav-count-posts'), navCountDrafts: $('#nav-count-drafts'),
    statScheduled: $('#stat-scheduled'), statNext: $('#stat-next'), statNextLabel: $('#stat-next-label'),
    statPublished: $('#stat-published'), statDrafts: $('#stat-drafts'),
    composerTitle: $('#composer-title'), composerMode: $('#composer-mode'), autosave: $('#autosave'),
    discardBtn: $('#discard-btn'), text: $('#text'), counter: $('#counter'), ringFg: $('#ring-fg'),
    ringWrap: $('.ring-wrap'), editorHint: $('#editor-hint'),
    emojiBtn: $('#emoji-btn'), emojiPop: $('#emoji-pop'), tplJump: $('#tpl-jump'), saveTplBtn: $('#save-tpl-btn'),
    file: $('#image'), dropzone: $('#dropzone'), dzEmpty: $('.dz-empty'), dzHead: $('#dz-head'),
    dzCount: $('#dz-count'), dzGrid: $('#dz-grid'), pvGallery: $('#pv-gallery'),
    when: $('#when'), chips: $$('.chip[data-when]'),
    portfolioRow: $('#portfolio-row'), portfolioCheck: $('#portfolio-check'), portfolioHint: $('#portfolio-hint'),
    portfolioCard: $('#portfolio-card'), navPortfolio: $('#nav-portfolio'), sitePreviewBtn: $('#site-preview-btn'),
    siteIframe: $('#site-iframe'), siteFrame: $('#site-frame'), siteNote: $('#site-note'), siteUrl: $('#site-url'),
    siteOpen: $('#site-open'), siteReload: $('#site-reload'), siteDraftOption: $('#site-draft-option'),
    whenSummary: $('#when-summary'), saveDraftBtn: $('#save-draft-btn'), submitBtn: $('#submit-btn'),
    submitLabel: $('#submit-label'),
    preview: $('#preview'), pvAvatar: $('#pv-avatar'), pvName: $('#pv-name'), pvMeta: $('#pv-meta'),
    pvText: $('#pv-text'), upcomingList: $('#upcoming-list'),
    calTitle: $('#cal-title'), calWeekdays: $('#cal-weekdays'), calGrid: $('#cal-grid'),
    tabs: $$('.tab'), search: $('#search'), postsList: $('#posts-list'),
    draftsGrid: $('#drafts-grid'), builtinTemplates: $('#builtin-templates'), userTemplates: $('#user-templates'),
    drawer: $('#drawer'), drawerBackdrop: $('#drawer-backdrop'), drawerTitle: $('#drawer-title'),
    drawerBody: $('#drawer-body'), drawerFoot: $('#drawer-foot'), drawerClose: $('#drawer-close'),
    modal: $('#modal'), modalTitle: $('#modal-title'), modalText: $('#modal-text'), modalInput: $('#modal-input'),
    modalOk: $('#modal-ok'), modalCancel: $('#modal-cancel'), toasts: $('#toasts'),
  };

  const state = {
    view: 'compose',
    posts: [], drafts: [], templates: [], status: null,
    postsKey: '', filter: 'scheduled', search: '',
    calMonth: startOfMonth(new Date()),
    mode: 'new', editingId: null,
    // Attached images in order (first = cover). Each item is either a new local file
    // {kind:'new', file, url} or an image already on the server {kind:'keep', index, url}.
    images: [], dragImage: null, galleryKey: '',
    whenNow: false, device: 'desktop', expanded: false,
    drawerId: null, loginWatch: null,
    site: { mode: 'live', device: 'desktop', draftPath: null, info: null, loaded: null },
  };

  // =====================================================================
  // small helpers
  // =====================================================================
  function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) {
      if (c == null || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }

  function icon(name, cls = 'icon') {
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(NS, 'use');
    use.setAttribute('href', `#i-${name}`);
    svg.append(use);
    return svg;
  }

  async function api(method, url, body) {
    const opts = { method, headers: {} };
    if (method !== 'GET') opts.headers['X-CSRF-Token'] = CSRF;
    if (body instanceof FormData) opts.body = body;
    else if (body) { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
    let res;
    try { res = await fetch(url, opts); } catch {
      throw new Error("Can't reach the scheduler. Is its terminal window still open?");
    }
    let data = null;
    try { data = await res.json(); } catch { /* not JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `Request failed (HTTP ${res.status})`);
    return data;
  }

  function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
  const pad = (n) => String(n).padStart(2, '0');
  const toLocalInput = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  function startOfMonth(d) { return new Date(d.getFullYear(), d.getMonth(), 1); }
  function startOfDay(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
  const fmtTime = (d) => d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

  function fmtDate(iso, { weekday = true } = {}) {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      weekday: weekday ? 'short' : undefined, day: 'numeric', month: 'short',
      year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
      hour: '2-digit', minute: '2-digit',
    });
  }

  function dayLabel(d) {
    const diff = Math.round((startOfDay(d) - startOfDay(new Date())) / 86400000);
    if (diff === 0) return 'Today';
    if (diff === 1) return 'Tomorrow';
    if (diff === -1) return 'Yesterday';
    return d.toLocaleDateString(undefined, {
      weekday: 'short', day: 'numeric', month: 'short',
      year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
    });
  }

  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  function fmtRelative(iso) {
    const secs = (new Date(iso) - Date.now()) / 1000;
    const abs = Math.abs(secs);
    if (abs < 45) return secs >= 0 ? 'any moment now' : 'just now';
    if (abs < 3600) return rtf.format(Math.round(secs / 60), 'minute');
    if (abs < 86400) return rtf.format(Math.round(secs / 3600), 'hour');
    return rtf.format(Math.round(secs / 86400), 'day');
  }

  function compactUntil(iso) {
    let s = Math.max(0, (new Date(iso) - Date.now()) / 1000);
    if (s < 60) return 'now';
    const d = Math.floor(s / 86400); s -= d * 86400;
    const hr = Math.floor(s / 3600); s -= hr * 3600;
    const m = Math.floor(s / 60);
    if (d) return `${d}d ${hr}h`;
    if (hr) return `${hr}h ${m}m`;
    return `${m}m`;
  }

  const visLabel = (v) => (v === 'CONNECTIONS' ? 'Connections' : 'Anyone');
  const visIcon = (v) => (v === 'CONNECTIONS' ? 'users' : 'globe');
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  const firstLine = (text, max = 60) => {
    const line = (text || '').split('\n').find((l) => l.trim()) || '';
    return line.length > max ? `${line.slice(0, max - 1)}…` : line;
  };

  // =====================================================================
  // toasts & dialogs
  // =====================================================================
  function toast(message, kind = 'ok', action = null) {
    const el = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' },
      icon(kind === 'error' ? 'alert' : 'check'), h('div', {}, message));
    const remove = () => { el.classList.add('leaving'); setTimeout(() => el.remove(), 220); };
    if (action) {
      el.append(h('button', {
        class: 'link-btn', style: 'color:inherit;text-decoration:underline;margin-left:6px',
        onclick: () => { action.onClick(); remove(); },
      }, action.label));
    }
    els.toasts.append(el);
    setTimeout(remove, kind === 'error' ? 7000 : 4200);
  }

  function dialog({ title, message = '', ok = 'OK', cancel = 'Cancel', danger = false, input = null }) {
    return new Promise((resolve) => {
      els.modalTitle.textContent = title;
      els.modalText.textContent = message;
      els.modalText.hidden = !message;
      els.modalOk.textContent = ok;
      els.modalOk.className = `btn ${danger ? 'danger-solid' : 'primary'}`;
      els.modalCancel.textContent = cancel;
      els.modalInput.hidden = !input;
      if (input) { els.modalInput.value = input.value || ''; els.modalInput.placeholder = input.placeholder || ''; }
      els.modal.hidden = false;
      setTimeout(() => (input ? els.modalInput : els.modalOk).focus(), 0);

      const finish = (value) => {
        els.modal.hidden = true;
        els.modalOk.removeEventListener('click', onOk);
        els.modalCancel.removeEventListener('click', onCancel);
        els.modal.removeEventListener('click', onBackdrop);
        document.removeEventListener('keydown', onKey, true);
        resolve(value);
      };
      const onOk = () => finish(input ? (els.modalInput.value.trim() || null) : true);
      const onCancel = () => finish(input ? null : false);
      const onBackdrop = (e) => { if (e.target === els.modal) onCancel(); };
      const onKey = (e) => {
        if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); onCancel(); }
        else if (e.key === 'Enter' && input && document.activeElement === els.modalInput) { e.preventDefault(); onOk(); }
      };
      els.modalOk.addEventListener('click', onOk);
      els.modalCancel.addEventListener('click', onCancel);
      els.modal.addEventListener('click', onBackdrop);
      document.addEventListener('keydown', onKey, true);
    });
  }
  const confirmDialog = (opts) => dialog(opts);
  const promptDialog = (opts) => dialog({ ...opts, input: { placeholder: opts.placeholder, value: opts.value } });

  // =====================================================================
  // theme
  // =====================================================================
  function currentTheme() { return document.documentElement.dataset.theme || 'system'; }
  function applyTheme(theme) {
    if (theme === 'system') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
    try { if (theme === 'system') localStorage.removeItem('theme'); else localStorage.setItem('theme', theme); } catch { /* ignore */ }
    const iconName = { system: 'monitor', light: 'sun', dark: 'moon' }[theme];
    els.themeBtn.replaceChildren(icon(iconName));
    els.themeBtn.title = `Theme: ${theme} (click to change)`;
  }
  els.themeBtn.addEventListener('click', () => {
    const next = { system: 'light', light: 'dark', dark: 'system' }[currentTheme()];
    applyTheme(next);
    toast(`Theme: ${next === 'system' ? 'match your computer' : next}`);
  });

  // =====================================================================
  // navigation
  // =====================================================================
  function showView(view) {
    state.view = view;
    els.views.forEach((v) => { v.hidden = v.id !== `view-${view}`; });
    els.navItems.forEach((n) => n.classList.toggle('active', n.dataset.view === view));
    const [title, sub] = VIEWS[view];
    els.pageTitle.textContent = title;
    els.pageSub.textContent = sub;
    if (view === 'posts') renderPostsList();
    if (view === 'calendar') renderCalendar();
    if (view === 'drafts') { renderDrafts(); loadDrafts(); }
    if (view === 'templates') { renderTemplates(); loadTemplates(); }
    if (view === 'portfolio') loadSite();
    window.scrollTo({ top: 0, behavior: 'instant' in window ? 'instant' : 'auto' });
  }
  els.navItems.forEach((n) => n.addEventListener('click', () => showView(n.dataset.view)));
  $$('[data-goto]').forEach((b) => b.addEventListener('click', () => showView(b.dataset.goto)));

  els.newPostBtn.addEventListener('click', async () => {
    if (state.mode !== 'new') {
      const ok = await confirmDialog({ title: 'Start a new post?', message: 'You have unsaved changes in the editor. They will be discarded.', ok: 'Start new', danger: true });
      if (!ok) return;
      resetComposer();
    }
    showView('compose');
    els.text.focus();
  });

  // =====================================================================
  // text formatting (Unicode bold/italic, lists, emoji, placeholders)
  // =====================================================================
  const STYLE_RANGES = [ // [plain start, styled start, length]
    [65, 0x1D5D4, 26], [97, 0x1D5EE, 26], [48, 0x1D7EC, 10], // sans-serif bold A-Z a-z 0-9
    [65, 0x1D608, 26], [97, 0x1D622, 26],                     // sans-serif italic A-Z a-z
  ];
  function toPlainChar(ch) {
    const c = ch.codePointAt(0);
    for (const [base, start, len] of STYLE_RANGES) if (c >= start && c < start + len) return String.fromCodePoint(base + c - start);
    return ch;
  }
  function toStyledChar(ch, style) {
    const c = ch.codePointAt(0);
    const [up, low, dig] = style === 'bold' ? [0x1D5D4, 0x1D5EE, 0x1D7EC] : [0x1D608, 0x1D622, null];
    if (c >= 65 && c <= 90) return String.fromCodePoint(up + c - 65);
    if (c >= 97 && c <= 122) return String.fromCodePoint(low + c - 97);
    if (dig && c >= 48 && c <= 57) return String.fromCodePoint(dig + c - 48);
    return ch;
  }
  const mapChars = (s, fn) => Array.from(s, fn).join('');
  const plainText = (s) => mapChars(s, toPlainChar);

  function replaceSelection(text, { selectInserted = false } = {}) {
    const ta = els.text;
    ta.focus();
    const start = ta.selectionStart;
    let ok = false;
    try { ok = document.execCommand('insertText', false, text); } catch { ok = false; }
    if (!ok) ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, 'end');
    if (selectInserted) ta.setSelectionRange(start, start + text.length);
    onTextChanged();
  }

  function applyStyle(style) {
    const ta = els.text;
    const { selectionStart: s, selectionEnd: e } = ta;
    if (s === e) { toast('Select some text first.', 'error'); ta.focus(); return; }
    const sel = ta.value.slice(s, e);
    const plain = plainText(sel);
    let out = plain;
    if (style !== 'plain') {
      const styled = mapChars(plain, (c) => toStyledChar(c, style));
      out = sel === styled ? plain : styled;
    }
    replaceSelection(out, { selectInserted: true });
  }

  function applyList(kind) {
    const ta = els.text;
    const v = ta.value;
    const s = v.lastIndexOf('\n', ta.selectionStart - 1) + 1;
    let e = v.indexOf('\n', ta.selectionEnd);
    if (e === -1) e = v.length;
    const lines = v.slice(s, e).split('\n');
    const marker = kind === 'bullets' ? /^• / : /^\d+\. /;
    const strip = (l) => l.replace(/^(• |\d+\. )/, '');
    const allMarked = lines.filter((l) => l.trim()).every((l) => marker.test(l)) && lines.some((l) => l.trim());
    let n = 0;
    const out = lines.map((l) => {
      if (allMarked) return strip(l);
      if (!l.trim() && lines.length > 1) return l;
      n += 1;
      return (kind === 'bullets' ? '• ' : `${n}. `) + strip(l);
    }).join('\n');
    ta.focus();
    ta.setSelectionRange(s, e);
    replaceSelection(out, { selectInserted: lines.length > 1 });
  }

  $$('.tool[data-fmt]').forEach((b) => b.addEventListener('click', () => {
    const f = b.dataset.fmt;
    if (f === 'bullets' || f === 'numbers') applyList(f); else applyStyle(f);
  }));

  // emoji picker
  els.emojiPop.append(...EMOJI.map((em) => h('button', {
    type: 'button', title: em, onclick: () => { replaceSelection(em); els.emojiPop.hidden = true; },
  }, em)));
  els.emojiBtn.addEventListener('click', (e) => { e.stopPropagation(); els.emojiPop.hidden = !els.emojiPop.hidden; });
  document.addEventListener('click', (e) => { if (!els.emojiPop.hidden && !e.target.closest('.popover-wrap')) els.emojiPop.hidden = true; });

  els.text.addEventListener('keydown', (e) => {
    if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
      const v = els.text.value;
      const re = /\[[^\]\n]{1,80}\]/g;
      re.lastIndex = els.text.selectionEnd;
      let m = re.exec(v);
      if (!m) { re.lastIndex = 0; m = re.exec(v); }
      if (m) { e.preventDefault(); els.text.setSelectionRange(m.index, m.index + m[0].length); }
    } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'b' || e.key === 'i')) {
      e.preventDefault();
      applyStyle(e.key === 'b' ? 'bold' : 'italic');
    }
  });

  // =====================================================================
  // composer
  // =====================================================================
  const visibility = () => $('input[name="visibility"]:checked').value;
  const portfolioEnabled = () => !!(state.status && state.status.portfolio && state.status.portfolio.enabled);
  const wantsPortfolio = () => portfolioEnabled() && els.portfolioCheck.checked && !els.portfolioCheck.disabled;

  function updatePortfolioRow() {
    els.portfolioRow.hidden = !portfolioEnabled();
    const isPublic = visibility() === 'PUBLIC';
    els.portfolioCheck.disabled = !isPublic;
    els.portfolioRow.classList.toggle('disabled', !isPublic);
    els.portfolioHint.textContent = isPublic
      ? 'Once it\'s live on LinkedIn, it appears in the “Lately” section of your portfolio site.'
      : 'Only posts visible to Anyone can go on your public portfolio.';
  }

  function portfolioLabel(p) {
    if (!p.portfolio) return null;
    if (p.portfolio === 'added') return ['On portfolio', true];
    if (p.portfolio === 'remove') return ['Leaving portfolio…', false];
    return [p.status === 'published' ? 'Adding to portfolio…' : 'Goes to portfolio', false];
  }

  function updateCounter() {
    const n = els.text.value.trim().length; // UTF-16 units, matching the server
    els.counter.textContent = `${n.toLocaleString()} / ${MAX.toLocaleString()}`;
    els.ringFg.style.strokeDashoffset = String(RING_C * (1 - Math.min(n / MAX, 1)));
    els.ringWrap.classList.toggle('near', n > MAX * 0.9 && n <= MAX);
    els.ringWrap.classList.toggle('over', n > MAX);
    els.submitBtn.disabled = n > MAX;
  }

  function moreCutIndex(text) {
    const maxChars = state.device === 'mobile' ? 140 : 210;
    let lines = 0;
    let idx = text.length;
    for (let i = 0; i < text.length; i += 1) {
      if (text[i] === '\n' && ++lines >= 3) { idx = i; break; }
    }
    idx = Math.min(idx, maxChars);
    if (idx >= text.length) return null;
    const space = text.lastIndexOf(' ', idx);
    let cut = space > idx - 25 && space > 0 ? space : idx;
    if (/[\uD800-\uDBFF]/.test(text[cut - 1] || '')) cut -= 1;
    return cut;
  }

  const hasImages = () => state.images.length > 0;

  function whenDate() {
    if (state.whenNow) return new Date();
    return els.when.value ? new Date(els.when.value) : null;
  }

  function updateWhenSummary() {
    const d = whenDate();
    const audience = visLabel(visibility());
    const also = wantsPortfolio() ? ' · also on your portfolio' : '';
    if (state.whenNow) {
      els.whenSummary.replaceChildren(icon('zap'), h('span', {}, 'Publishes ', h('b', {}, 'right away'), ` · visible to ${audience}${also}`));
    } else if (d) {
      const past = d <= new Date();
      els.whenSummary.replaceChildren(icon(past ? 'alert' : 'clock'), h('span', {},
        past ? 'That time has passed. Pick a later time.' : ['Publishes ', h('b', {}, fmtDate(d.toISOString())), ` · ${fmtRelative(d.toISOString())} · visible to ${audience}${also}`]));
    } else {
      els.whenSummary.replaceChildren(icon('clock'), h('span', {}, 'Pick when it should go out.'));
    }
  }

  function updatePreview() {
    const account = state.status && state.status.account;
    const name = (account && account.name) || 'You';
    els.pvName.textContent = name;
    els.pvAvatar.textContent = name.trim().charAt(0).toUpperCase() || '?';
    const d = whenDate();
    const when = state.whenNow || !d ? 'Now' : dayLabel(d) + ' ' + fmtTime(d);
    els.pvMeta.replaceChildren(h('span', {}, `${when} · `), icon(visIcon(visibility())));
    els.preview.classList.toggle('mobile', state.device === 'mobile');

    const text = els.text.value.trim();
    if (!text) {
      els.pvText.className = 'pv-text placeholder';
      els.pvText.textContent = 'Your post will appear here as you type.';
    } else {
      els.pvText.className = 'pv-text';
      const cut = state.expanded ? null : moreCutIndex(text);
      if (cut == null) {
        els.pvText.replaceChildren(text);
      } else {
        els.pvText.replaceChildren(text.slice(0, cut).trimEnd(), '… ',
          h('button', { type: 'button', class: 'pv-more', onclick: () => { state.expanded = true; updatePreview(); } }, 'more'));
      }
    }
    renderPreviewGallery();
    updateWhenSummary();
  }

  // LinkedIn-style arrangement: 1 full, 2 side by side, 3 = big + two, 4 = grid, 5+ = 2 + 3 with "+N".
  function renderPreviewGallery() {
    const imgs = state.images;
    const key = imgs.map((it) => `${it.id}:${it.alt}`).join('|');
    if (key === state.galleryKey) return;
    state.galleryKey = key;
    els.pvGallery.hidden = !imgs.length;
    if (!imgs.length) { els.pvGallery.replaceChildren(); return; }
    const shown = imgs.slice(0, 5);
    const extra = imgs.length - shown.length;
    els.pvGallery.dataset.count = String(shown.length);
    els.pvGallery.replaceChildren(...shown.map((it, i) => h('div', {
      class: `pv-tile${i === shown.length - 1 && extra > 0 ? ' pv-more' : ''}`,
      'data-more': i === shown.length - 1 && extra > 0 ? `+${extra}` : null,
    }, h('img', { src: it.url, alt: it.alt || '' }))));
  }

  function updateModeUI() {
    const titles = { new: 'Create a post', 'edit-post': `Edit post #${state.editingId}`, 'edit-draft': `Draft #${state.editingId}` };
    const modes = { new: '', 'edit-post': 'Editing a scheduled post · changes apply when you save', 'edit-draft': 'Working on a saved draft' };
    els.composerTitle.textContent = titles[state.mode];
    els.composerMode.textContent = modes[state.mode];
    els.submitLabel.textContent = state.mode === 'edit-post' ? 'Save changes' : state.whenNow ? 'Post now' : 'Schedule';
    els.submitBtn.replaceChildren(icon(state.whenNow && state.mode !== 'edit-post' ? 'zap' : state.mode === 'edit-post' ? 'check' : 'send'), els.submitLabel);
    els.saveDraftBtn.hidden = state.mode === 'edit-post';
    els.saveDraftBtn.replaceChildren(icon('save'), state.mode === 'edit-draft' ? 'Update draft' : 'Save draft');
    els.discardBtn.hidden = state.mode === 'new' && !els.text.value.trim() && !hasImages();
    els.discardBtn.textContent = { new: 'Clear', 'edit-post': 'Cancel editing', 'edit-draft': 'Close draft' }[state.mode];
    $$('.post-row').forEach((r) => r.classList.toggle('editing', state.mode === 'edit-post' && Number(r.dataset.id) === state.editingId));
  }

  const autosave = debounce(() => {
    if (state.mode !== 'new') { els.autosave.textContent = ''; return; }
    const data = { text: els.text.value, visibility: visibility(), when: els.when.value, whenNow: state.whenNow, portfolio: els.portfolioCheck.checked };
    try {
      if (data.text.trim()) localStorage.setItem(AUTOSAVE_KEY, JSON.stringify(data));
      else localStorage.removeItem(AUTOSAVE_KEY);
      els.autosave.textContent = data.text.trim() ? 'Autosaved on this device' : '';
    } catch { els.autosave.textContent = ''; }
  }, 400);
  function clearAutosave() { try { localStorage.removeItem(AUTOSAVE_KEY); } catch { /* ignore */ } els.autosave.textContent = ''; }

  function onTextChanged() {
    state.expanded = false;
    updatePortfolioRow();
    updateCounter();
    updatePreview();
    updateModeUI();
    autosave();
  }

  // ---- images (up to MAX_IMAGES, in order; the first is the cover) ----
  let imageSeq = 0;
  const newImageItem = (file, alt = '') => ({ id: ++imageSeq, kind: 'new', file, url: URL.createObjectURL(file), alt });
  const keepImageItem = (img, index) => ({ id: ++imageSeq, kind: 'keep', index, url: img.url, alt: img.alt || '' });
  const releaseImages = (items) => items.forEach((it) => { if (it.kind === 'new') URL.revokeObjectURL(it.url); });

  // Server image list -> 'keep' items (indices refer to the server's order; missing files are dropped).
  function keepItemsFrom(images) {
    const items = (images || []).map((img, i) => ({ img, i })).filter((x) => !x.img.missing).map((x) => keepImageItem(x.img, x.i));
    if (items.length < (images || []).length) toast('Some image files were missing on disk and were left out.', 'error');
    return items;
  }

  function setImages(items) {
    releaseImages(state.images.filter((it) => !items.includes(it)));
    state.images = items;
    renderImages();
  }

  function addImageFiles(files, { quiet = false } = {}) {
    let added = 0;
    let rejected = 0;
    for (const file of files) {
      if (state.images.length >= MAX_IMAGES) { toast(`A post can have up to ${MAX_IMAGES} images.`, 'error'); break; }
      if (!IMAGE_TYPES.includes(file.type) || file.size > MAX_IMAGE_BYTES) { rejected += 1; continue; }
      state.images.push(newImageItem(file));
      added += 1;
    }
    if (rejected) toast(`${plural(rejected, 'file')} skipped: use PNG, JPG or GIF up to 10 MB. For a PDF certificate: Win+Shift+S, select it, then Ctrl+V here.`, 'error');
    if (added) {
      renderImages();
      if (!quiet) toast(`${plural(added, 'image')} added (${state.images.length} of ${MAX_IMAGES}).`);
    }
    return added;
  }

  function removeImageItem(id) {
    const item = state.images.find((it) => it.id === id);
    if (!item) return;
    releaseImages([item]);
    state.images = state.images.filter((it) => it.id !== id);
    renderImages();
  }

  function moveImageTo(id, target) {
    const from = state.images.findIndex((it) => it.id === id);
    if (from < 0 || target < 0 || target >= state.images.length || from === target) { renderImages(); return; }
    const [item] = state.images.splice(from, 1);
    state.images.splice(target, 0, item);
    renderImages();
  }

  function renderImages() {
    const n = state.images.length;
    els.dzEmpty.hidden = n > 0;
    els.dzHead.hidden = n === 0;
    els.dzGrid.hidden = n === 0;
    els.dzCount.textContent = n > 1 ? `${n} images · posted together as one multi-image post` : '1 image';
    const tiles = state.images.map((it, i) => h('figure', { class: 'dz-thumb', 'data-id': it.id },
      h('img', { src: it.url, alt: it.alt || `Image ${i + 1}`, title: 'Drag to reorder' }),
      h('span', { class: `dz-num${i === 0 && n > 1 ? ' cover' : ''}` }, String(i + 1)),
      h('div', { class: 'dz-tools' },
        i > 0 ? h('button', { type: 'button', class: 'dz-tool', title: 'Move earlier', 'aria-label': `Move image ${i + 1} earlier`, onclick: () => moveImageTo(it.id, i - 1) }, icon('left')) : null,
        i < n - 1 ? h('button', { type: 'button', class: 'dz-tool', title: 'Move later', 'aria-label': `Move image ${i + 1} later`, onclick: () => moveImageTo(it.id, i + 1) }, icon('right')) : null,
        h('button', { type: 'button', class: 'dz-tool danger', title: 'Remove', 'aria-label': `Remove image ${i + 1}`, onclick: () => removeImageItem(it.id) }, icon('x'))),
      h('input', {
        class: 'dz-alt', type: 'text', maxlength: '1000', value: it.alt,
        placeholder: `Describe image ${i + 1}`, 'aria-label': `Description of image ${i + 1}`,
        oninput: (e) => { it.alt = e.target.value; state.galleryKey = ''; renderPreviewGallery(); },
      })));
    if (n < MAX_IMAGES) {
      tiles.push(h('button', { type: 'button', class: 'dz-add', onclick: () => els.file.click() },
        icon('plus'), n ? 'Add more' : 'Add images', h('span', { class: 'muted xs' }, `${MAX_IMAGES - n} left`)));
    }
    els.dzGrid.replaceChildren(...tiles);
    updatePreview();
    updateModeUI();
  }

  async function imageUrlToFile(url, name = 'image') {
    const res = await fetch(url);
    if (!res.ok) throw new Error('Could not copy the image.');
    const blob = await res.blob();
    const ext = blob.type === 'image/jpeg' ? 'jpg' : blob.type === 'image/gif' ? 'gif' : 'png';
    return new File([blob], `${name}.${ext}`, { type: blob.type });
  }

  els.dzEmpty.addEventListener('click', () => els.file.click());
  els.dzEmpty.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); els.file.click(); } });
  els.file.addEventListener('change', () => { addImageFiles([...els.file.files]); els.file.value = ''; });

  // Dropping files from the computer onto the box adds them…
  const isFileDrag = (e) => state.dragImage == null && [...(e.dataTransfer ? e.dataTransfer.types : [])].includes('Files');
  ['dragenter', 'dragover'].forEach((t) => els.dropzone.addEventListener(t, (e) => {
    if (!isFileDrag(e)) return;
    e.preventDefault();
    els.dropzone.classList.add('drag');
  }));
  els.dropzone.addEventListener('dragleave', (e) => { if (!els.dropzone.contains(e.relatedTarget)) els.dropzone.classList.remove('drag'); });
  els.dropzone.addEventListener('drop', (e) => {
    els.dropzone.classList.remove('drag');
    if (!isFileDrag(e)) return;
    e.preventDefault();
    addImageFiles([...e.dataTransfer.files]);
  });
  // …while dragging a thumbnail onto another one reorders them.
  els.dzGrid.addEventListener('dragstart', (e) => {
    const tile = e.target.closest('.dz-thumb');
    if (!tile || e.target.tagName !== 'IMG') return;
    state.dragImage = Number(tile.dataset.id);
    tile.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
  });
  els.dzGrid.addEventListener('dragover', (e) => {
    if (state.dragImage == null) return;
    e.preventDefault();
    const over = e.target.closest('.dz-thumb');
    $$('.dz-thumb', els.dzGrid).forEach((t) => t.classList.toggle('drop-target', t === over && Number(t.dataset.id) !== state.dragImage));
  });
  els.dzGrid.addEventListener('drop', (e) => {
    if (state.dragImage == null) return;
    e.preventDefault();
    e.stopPropagation();
    const over = e.target.closest('.dz-thumb');
    const id = state.dragImage;
    state.dragImage = null;
    moveImageTo(id, over ? state.images.findIndex((it) => it.id === Number(over.dataset.id)) : state.images.length - 1);
  });
  els.dzGrid.addEventListener('dragend', () => {
    state.dragImage = null;
    $$('.dz-thumb', els.dzGrid).forEach((t) => t.classList.remove('dragging', 'drop-target'));
  });

  document.addEventListener('paste', (e) => {
    if (state.view !== 'compose' || !els.modal.hidden) return;
    const files = [...(e.clipboardData ? e.clipboardData.items : [])]
      .filter((i) => i.kind === 'file' && i.type.startsWith('image/'))
      .map((i) => {
        const blob = i.getAsFile();
        const ext = blob.type === 'image/jpeg' ? 'jpg' : blob.type === 'image/gif' ? 'gif' : 'png';
        return new File([blob], `pasted-${Date.now()}.${ext}`, { type: blob.type });
      });
    if (!files.length) return;
    e.preventDefault();
    addImageFiles(files);
  });

  // ---- time ----
  function highlightChip(mode) { els.chips.forEach((c) => c.classList.toggle('active', c.dataset.when === mode)); }

  function setWhen(mode) {
    const d = new Date();
    if (mode === '+60') d.setTime(d.getTime() + 3600 * 1000);
    else if (mode === 'today-18') d.setHours(18, 0, 0, 0);
    else if (mode === 'tomorrow-9') { d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); }
    else if (mode === 'nextweekday-9') {
      do { d.setDate(d.getDate() + 1); } while (d.getDay() === 0 || d.getDay() === 6);
      d.setHours(9, 0, 0, 0);
    }
    state.whenNow = mode === 'now';
    els.when.value = toLocalInput(d);
    highlightChip(mode);
    onTextChanged();
  }

  function setWhenDate(d) {
    state.whenNow = false;
    els.when.value = toLocalInput(d);
    highlightChip(null);
    onTextChanged();
  }

  function refreshChips() {
    const now = new Date();
    const today18 = els.chips.find((c) => c.dataset.when === 'today-18');
    if (today18) today18.disabled = now.getHours() >= 18;
    els.when.min = toLocalInput(now);
  }

  els.chips.forEach((c) => c.addEventListener('click', () => setWhen(c.dataset.when)));
  els.when.addEventListener('input', () => { state.whenNow = false; highlightChip(null); onTextChanged(); });
  $$('input[name="visibility"]').forEach((r) => r.addEventListener('change', onTextChanged));
  els.portfolioCheck.addEventListener('change', () => { updateWhenSummary(); autosave(); });
  $$('input[name="device"]').forEach((r) => r.addEventListener('change', () => { state.device = r.value; state.expanded = false; updatePreview(); }));
  els.text.addEventListener('input', onTextChanged);

  // ---- modes ----
  function resetComposer() {
    state.mode = 'new';
    state.editingId = null;
    els.file.value = '';
    els.text.value = '';
    els.portfolioCheck.checked = false;
    $('input[name="visibility"][value="PUBLIC"]').checked = true;
    setWhen('tomorrow-9');
    setImages([]);
    updateCounter();
    updateModeUI();
  }

  function loadIntoComposer({ text = '', vis = 'PUBLIC', images = [], when = null, portfolio = false }) {
    els.text.value = text;
    $(`input[name="visibility"][value="${vis}"]`).checked = true;
    els.portfolioCheck.checked = !!portfolio;
    if (when) setWhenDate(when); else setWhen('tomorrow-9');
    setImages(images);
    onTextChanged();
  }

  function startEditPost(post) {
    resetComposer();
    state.mode = 'edit-post';
    state.editingId = post.id;
    const at = new Date(post.publish_at);
    loadIntoComposer({
      text: post.text, vis: post.visibility, images: keepItemsFrom(post.images),
      when: at > new Date() ? at : new Date(Date.now() + 5 * 60 * 1000),
      portfolio: post.portfolio === 'want',
    });
    closeDrawer();
    showView('compose');
    els.text.focus();
  }

  function startEditDraft(draft) {
    resetComposer();
    state.mode = 'edit-draft';
    state.editingId = draft.id;
    loadIntoComposer({ text: draft.text, vis: draft.visibility, images: keepItemsFrom(draft.images), portfolio: draft.portfolio });
    showView('compose');
    els.text.focus();
  }

  // Server images -> fresh local files (used when the result is a brand-new post or a preview).
  async function imagesAsNewItems(images, prefix) {
    const items = [];
    for (const [n, img] of (images || []).entries()) {
      if (img.missing) continue;
      items.push(newImageItem(await imageUrlToFile(img.url, `${prefix}-${n + 1}`), img.alt || ''));
    }
    return items;
  }

  async function duplicatePost(post) {
    resetComposer();
    let images = [];
    try { images = await imagesAsNewItems(post.images, `post-${post.id}`); } catch (err) { toast(err.message, 'error'); }
    loadIntoComposer({ text: post.text, vis: post.visibility, images, portfolio: post.portfolio === 'want' || post.portfolio === 'added' });
    closeDrawer();
    showView('compose');
    toast('Copied into the editor. Pick a new time and schedule it.');
    els.text.focus();
  }

  async function useTemplateText(text) {
    if (els.text.value.trim()) {
      const ok = await confirmDialog({ title: 'Replace current text?', message: 'The editor already has text. Using this template will replace it.', ok: 'Replace' });
      if (!ok) return;
    }
    if (state.mode === 'edit-post') resetComposer();
    els.text.value = text;
    onTextChanged();
    showView('compose');
    els.text.focus();
    const m = PLACEHOLDER_RE.exec(text);
    if (m) els.text.setSelectionRange(m.index, m.index + m[0].length);
    toast('Template added. Press Tab to jump to the next [placeholder].');
  }

  els.discardBtn.addEventListener('click', async () => {
    const msg = state.mode === 'new'
      ? { title: 'Clear the editor?', message: 'Your text and images will be removed.', ok: 'Clear', danger: true }
      : { title: state.mode === 'edit-post' ? 'Stop editing?' : 'Close this draft?', message: 'Unsaved changes will be lost.', ok: 'Discard changes', danger: true };
    if (!(await confirmDialog(msg))) return;
    resetComposer();
    clearAutosave();
  });

  els.tplJump.addEventListener('click', () => showView('templates'));

  els.saveTplBtn.addEventListener('click', async () => {
    const text = els.text.value.trim();
    if (!text) { toast('Write something first, then save it as a template.', 'error'); return; }
    const title = await promptDialog({
      title: 'Save as template', message: 'Give it a name you will recognise later.',
      placeholder: 'e.g. Weekly learning update', ok: 'Save template', value: firstLine(text, 40),
    });
    if (!title) return;
    try {
      await api('POST', '/api/templates', { title, text });
      toast(`Saved template “${title}”.`, 'ok', { label: 'View', onClick: () => showView('templates') });
      loadTemplates();
    } catch (err) { toast(err.message, 'error'); }
  });

  // The ordered image list is sent as "slots": keep server image #i, or upload new file #n.
  function appendImages(fd, items) {
    const slots = [];
    let n = 0;
    for (const it of items) {
      if (it.kind === 'keep') {
        slots.push({ keep: it.index, alt: it.alt });
      } else {
        fd.append('image_files', it.file, it.file.name || `image-${n + 1}.png`);
        slots.push({ new: n, alt: it.alt });
        n += 1;
      }
    }
    fd.append('image_slots', JSON.stringify(slots));
  }

  function composerForm() {
    const fd = new FormData();
    fd.append('text', els.text.value);
    fd.append('visibility', visibility());
    appendImages(fd, state.images);
    if (wantsPortfolio()) fd.append('portfolio', '1');
    return fd;
  }

  async function submitComposer() {
    const text = els.text.value.trim();
    if (!text) { toast('Write something first.', 'error'); els.text.focus(); return; }
    if (text.length > MAX) { toast(`The post is over ${MAX.toLocaleString()} characters.`, 'error'); return; }
    const when = state.whenNow ? 'now' : els.when.value;
    if (!when) { toast('Pick when the post should go out.', 'error'); els.when.focus(); return; }
    if (!state.whenNow && new Date(when) <= new Date()) {
      toast('That time has already passed. Pick a later time, or choose Now.', 'error'); return;
    }
    if (PLACEHOLDER_RE.test(text)) {
      const ok = await confirmDialog({
        title: 'Placeholders still in the text',
        message: `Your post still contains ${text.match(PLACEHOLDER_RE)[0]} or similar. Brackets will be published as written.`,
        ok: 'Continue anyway', cancel: 'Go back and edit',
      });
      if (!ok) return;
    }
    if (state.whenNow) {
      const ok = await confirmDialog({
        title: 'Publish now?',
        message: `This goes live on your LinkedIn profile right away, visible to ${visLabel(visibility()) === 'Anyone' ? 'anyone' : 'your connections'}.`,
        ok: 'Publish now',
      });
      if (!ok) return;
    }

    const fd = composerForm();
    fd.append('when', when);
    if (state.mode === 'edit-draft') fd.append('draft_id', String(state.editingId));
    const mode = state.mode;
    const posting = state.whenNow;
    els.submitBtn.disabled = true;
    try {
      const res = mode === 'edit-post'
        ? await api('PUT', `/api/posts/${state.editingId}`, fd)
        : await api('POST', '/api/posts', fd);
      toast(mode === 'edit-post' ? 'Changes saved.'
        : posting ? 'Sending to LinkedIn now…'
          : `Scheduled for ${fmtDate(res.post.publish_at)}.`,
      'ok', { label: 'View', onClick: () => openDrawer(res.post.id) });
      resetComposer();
      clearAutosave();
      await Promise.all([loadPosts(true), mode === 'edit-draft' ? loadDrafts() : null]);
      if (posting) { setTimeout(() => loadPosts(true), 3000); setTimeout(() => loadPosts(true), 8000); }
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      updateCounter();
    }
  }

  async function saveDraft() {
    if (!els.text.value.trim() && !hasImages()) { toast('Nothing to save yet.', 'error'); return; }
    if (els.text.value.trim().length > MAX) { toast(`The draft is over ${MAX.toLocaleString()} characters.`, 'error'); return; }
    const editing = state.mode === 'edit-draft';
    els.saveDraftBtn.disabled = true;
    try {
      const res = editing
        ? await api('PUT', `/api/drafts/${state.editingId}`, composerForm())
        : await api('POST', '/api/drafts', composerForm());
      if (editing) {
        // The server now holds every image; continue from its copy (indices may have changed).
        setImages(keepItemsFrom(res.draft.images));
        toast('Draft updated.');
      } else {
        resetComposer();
        clearAutosave();
        toast('Saved to drafts.', 'ok', { label: 'View drafts', onClick: () => showView('drafts') });
      }
      loadDrafts();
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      els.saveDraftBtn.disabled = false;
    }
  }

  els.submitBtn.addEventListener('click', submitComposer);
  els.saveDraftBtn.addEventListener('click', saveDraft);

  // =====================================================================
  // dashboard: stats & coming up
  // =====================================================================
  const scheduled = () => state.posts.filter((p) => p.status === 'queued' || p.status === 'publishing')
    .sort((a, b) => a.publish_at.localeCompare(b.publish_at));

  function renderStats() {
    const upcoming = scheduled();
    els.statScheduled.textContent = upcoming.length;
    const next = upcoming[0];
    if (next) {
      els.statNext.textContent = compactUntil(next.publish_at);
      const d = new Date(next.publish_at);
      els.statNextLabel.textContent = `Next post · ${dayLabel(d)} ${fmtTime(d)}`;
    } else {
      els.statNext.textContent = '–';
      els.statNextLabel.textContent = 'Nothing scheduled';
    }
    const now = new Date();
    els.statPublished.textContent = state.posts.filter((p) => {
      if (p.status !== 'published' || !p.published_at) return false;
      const d = new Date(p.published_at);
      return d.getMonth() === now.getMonth() && d.getFullYear() === now.getFullYear();
    }).length;
    els.statDrafts.textContent = state.drafts.length;
    els.navCountPosts.textContent = upcoming.length || '';
    els.navCountDrafts.textContent = state.drafts.length || '';
  }

  function renderUpcoming() {
    const items = scheduled().slice(0, 5);
    if (!items.length) {
      els.upcomingList.replaceChildren(h('li', { class: 'mini-empty' }, 'Nothing scheduled yet. Your next posts will show up here.'));
      return;
    }
    els.upcomingList.replaceChildren(...items.map((p) => {
      const d = new Date(p.publish_at);
      return h('li', { class: 'mini-item', tabindex: '0', onclick: () => openDrawer(p.id), onkeydown: (e) => { if (e.key === 'Enter') openDrawer(p.id); } },
        h('div', { class: 'mini-when' }, h('b', {}, dayLabel(d)), h('span', {}, fmtTime(d))),
        h('div', { class: 'mini-text' }, firstLine(p.text, 90)),
        p.image_url ? icon('image') : null,
        icon(visIcon(p.visibility)));
    }));
  }

  // =====================================================================
  // posts list
  // =====================================================================
  function postDate(p) { return new Date(p.status === 'published' && p.published_at ? p.published_at : p.publish_at); }

  function filteredPosts() {
    const q = plainText(state.search.trim().toLowerCase());
    let list = state.posts.filter((p) => {
      switch (state.filter) {
        case 'scheduled': return p.status === 'queued' || p.status === 'publishing';
        case 'published': return p.status === 'published';
        case 'failed': return p.status === 'failed';
        case 'cancelled': return p.status === 'cancelled';
        default: return true;
      }
    });
    if (q) list = list.filter((p) => plainText(p.text.toLowerCase()).includes(q));
    const asc = state.filter === 'scheduled';
    return list.sort((a, b) => (asc ? 1 : -1) * (postDate(a) - postDate(b)));
  }

  function statusBadge(p) {
    if (p.status === 'queued' && p.attempts) return h('span', { class: 'badge retrying' }, 'Retrying');
    const labels = { queued: 'Scheduled', publishing: 'Publishing', published: 'Published', failed: 'Failed', cancelled: 'Cancelled' };
    return h('span', { class: `badge ${p.status}` }, labels[p.status]);
  }

  function quickActions(p) {
    const stop = (fn) => (e) => { e.stopPropagation(); fn(); };
    const btn = (label, ic, fn, cls = 'ghost') => h('button', { type: 'button', class: `btn sm ${cls}`, onclick: stop(fn) }, icon(ic), label);
    if (p.status === 'queued') return [btn('Edit', 'compose', () => startEditPost(p))];
    if (p.status === 'failed') return [btn('Retry', 'refresh', () => postAction(p, 'retry'))];
    if (p.status === 'published' && p.post_url) {
      return [h('a', { class: 'btn sm ghost', href: p.post_url, target: '_blank', rel: 'noopener', onclick: (e) => e.stopPropagation() }, icon('external'), 'View')];
    }
    return [];
  }

  function renderPostRow(p) {
    const d = postDate(p);
    let thumb;
    const count = (p.images || []).length;
    if (!p.image_url) thumb = h('div', { class: 'thumb none' }, icon('draft'));
    else if (p.image_missing) thumb = h('div', { class: 'thumb missing' }, 'Image missing');
    else thumb = h('span', { class: 'thumb-wrap' },
      h('img', { class: 'thumb', src: p.image_url, alt: p.alt_text || '', loading: 'lazy' }),
      count > 1 ? h('span', { class: 'thumb-count', title: `${count} images` }, `+${count - 1}`) : null);

    let note = null;
    if (p.status === 'failed' && p.last_error) note = h('div', { class: 'row-error' }, p.last_error);
    else if (p.status === 'queued' && p.next_attempt_at) note = h('div', { class: 'row-error soft' }, `Attempt ${p.attempts} didn't go through. Retrying ${fmtRelative(p.next_attempt_at)}.`);

    const upcoming = p.status === 'queued' || p.status === 'publishing';
    return h('li', {
      class: `post-row${state.mode === 'edit-post' && state.editingId === p.id ? ' editing' : ''}`,
      'data-id': p.id, tabindex: '0',
      onclick: () => openDrawer(p.id), onkeydown: (e) => { if (e.key === 'Enter') openDrawer(p.id); },
    },
    h('div', { class: 'row-time' }, fmtTime(d), h('small', {}, upcoming ? fmtRelative(d.toISOString()) : statusVerb(p))),
    thumb,
    h('div', { class: 'row-body' },
      h('p', { class: 'row-text' }, p.text),
      h('div', { class: 'row-meta' }, statusBadge(p),
        portfolioLabel(p) ? h('span', { class: `badge portfolio${portfolioLabel(p)[1] ? ' on' : ''}` }, portfolioLabel(p)[0]) : null,
        h('span', { class: 'vis' }, icon(visIcon(p.visibility)), visLabel(p.visibility)),
        h('span', {}, `· ${p.chars.toLocaleString()} chars`), h('span', {}, `· #${p.id}`)),
      note),
    h('div', { class: 'row-actions' }, quickActions(p)));
  }

  function statusVerb(p) {
    return { published: 'published', failed: 'failed', cancelled: 'cancelled' }[p.status] || '';
  }

  function emptyState(iconName, title, text, action) {
    return h('div', { class: 'empty-state' },
      h('div', { class: 'empty-icon' }, icon(iconName)), h('h3', {}, title), h('p', {}, text),
      action ? h('button', { class: 'btn primary', onclick: action.onClick }, icon('plus'), action.label) : null);
  }

  function renderPostsList() {
    const counts = { scheduled: 0, published: 0, failed: 0, cancelled: 0 };
    for (const p of state.posts) {
      if (p.status === 'queued' || p.status === 'publishing') counts.scheduled += 1;
      else if (counts[p.status] !== undefined) counts[p.status] += 1;
    }
    for (const [k, v] of Object.entries(counts)) $(`#count-${k}`).textContent = v || '';

    const list = filteredPosts();
    if (!list.length) {
      const msgs = {
        scheduled: ['Nothing scheduled', 'Write a post and pick a time. It will wait here until then.'],
        published: ['Nothing published yet', 'Posts that go live will be listed here with a link to LinkedIn.'],
        failed: ['No failed posts', 'If LinkedIn ever rejects a post, it shows up here with the reason.'],
        cancelled: ['No cancelled posts', 'Posts you cancel are kept here until you remove them.'],
        all: ['No posts yet', 'Your scheduled and published posts will appear here.'],
      };
      const [title, text] = state.search ? ['No matches', `Nothing matches “${state.search}”.`] : msgs[state.filter];
      els.postsList.replaceChildren(emptyState('inbox', title, text,
        state.search ? null : { label: 'Write a post', onClick: () => showView('compose') }));
      return;
    }
    const groups = new Map();
    for (const p of list) {
      const key = dayKey(postDate(p));
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(p);
    }
    els.postsList.replaceChildren(...[...groups.values()].map((items) => h('section', {},
      h('h4', { class: 'day-title' }, dayLabel(postDate(items[0]))),
      h('ul', { class: 'post-rows' }, items.map(renderPostRow)))));
  }

  els.tabs.forEach((t) => t.addEventListener('click', () => {
    state.filter = t.dataset.filter;
    els.tabs.forEach((x) => x.classList.toggle('active', x === t));
    renderPostsList();
  }));
  els.search.addEventListener('input', debounce(() => { state.search = els.search.value; renderPostsList(); }, 150));

  // =====================================================================
  // calendar
  // =====================================================================
  const weekdayNames = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' }));
  els.calWeekdays.replaceChildren(...weekdayNames.map((n) => h('div', {}, n)));

  function renderCalendar() {
    const first = state.calMonth;
    els.calTitle.textContent = first.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
    const start = new Date(first);
    start.setDate(1 - ((first.getDay() + 6) % 7)); // back to Monday
    const today = startOfDay(new Date());

    const byDay = new Map();
    for (const p of state.posts) {
      const key = dayKey(postDate(p));
      if (!byDay.has(key)) byDay.set(key, []);
      byDay.get(key).push(p);
    }

    const cells = [];
    for (let i = 0; i < 42; i += 1) {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      const inMonth = d.getMonth() === first.getMonth();
      const isToday = d.getTime() === today.getTime();
      const future = d >= today;
      const posts = (byDay.get(dayKey(d)) || []).sort((a, b) => postDate(a) - postDate(b));
      const cls = ['cal-day', inMonth ? '' : 'other', isToday ? 'today' : '', future ? 'future' : 'past'].filter(Boolean).join(' ');
      cells.push(h('div', {
        class: cls,
        title: future ? `Schedule a post on ${d.toLocaleDateString()}` : null,
        onclick: (e) => { if (future && !e.target.closest('.cal-chip')) composeOn(d); },
      },
      h('div', { class: 'cal-num' }, h('b', {}, d.getDate()), future ? h('span', { class: 'cal-add' }, icon('plus')) : null),
      h('div', { class: 'cal-items' }, posts.map((p) => h('button', {
        type: 'button', class: `cal-chip ${p.status === 'publishing' ? 'queued' : p.status}`,
        title: `${fmtTime(postDate(p))} · ${firstLine(p.text, 120)}`,
        onclick: (e) => { e.stopPropagation(); openDrawer(p.id); },
      }, h('b', {}, fmtTime(postDate(p))), firstLine(p.text, 40))))));
    }
    els.calGrid.replaceChildren(...cells);
  }

  function composeOn(day) {
    const d = new Date(day);
    const now = new Date();
    d.setHours(9, 0, 0, 0);
    if (d <= now) { d.setTime(now.getTime()); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1); }
    if (state.mode === 'edit-post') resetComposer();
    setWhenDate(d);
    showView('compose');
    els.text.focus();
    toast(`Scheduling for ${fmtDate(d.toISOString())}. Change the time if you like.`);
  }

  $('#cal-prev').addEventListener('click', () => { state.calMonth = new Date(state.calMonth.getFullYear(), state.calMonth.getMonth() - 1, 1); renderCalendar(); });
  $('#cal-next').addEventListener('click', () => { state.calMonth = new Date(state.calMonth.getFullYear(), state.calMonth.getMonth() + 1, 1); renderCalendar(); });
  $('#cal-today').addEventListener('click', () => { state.calMonth = startOfMonth(new Date()); renderCalendar(); });

  // =====================================================================
  // drafts & templates
  // =====================================================================
  function renderDrafts() {
    if (!state.drafts.length) {
      els.draftsGrid.replaceChildren(emptyState('draft', 'No drafts yet',
        'Click “Save draft” in the editor to keep an idea for later.', { label: 'Write something', onClick: () => showView('compose') }));
      return;
    }
    els.draftsGrid.replaceChildren(...state.drafts.map((d) => h('article', { class: 'tile' },
      h('div', { class: 'tile-head' },
        h('div', { class: 'tile-emoji' }, '📝'),
        h('div', {}, h('div', { class: 'tile-title' }, firstLine(d.text, 42) || (d.image_url ? 'Image post' : `Draft #${d.id}`)),
          h('div', { class: 'tile-sub' }, `Edited ${fmtRelative(d.updated_at)} · ${visLabel(d.visibility)} · ${d.chars.toLocaleString()} chars`))),
      d.image_url && !d.image_missing ? h('div', { class: 'tile-img-wrap' },
        h('img', { class: 'tile-img', src: d.image_url, alt: d.alt_text || '', loading: 'lazy' }),
        (d.images || []).length > 1 ? h('span', { class: 'thumb-count' }, `${d.images.length} images`) : null) : null,
      d.text ? h('p', { class: 'tile-text' }, d.text) : null,
      h('div', { class: 'tile-actions' },
        h('button', { class: 'btn primary sm', onclick: () => startEditDraft(d) }, icon('compose'), 'Continue'),
        h('button', { class: 'btn danger sm', onclick: () => deleteDraft(d) }, icon('trash'), 'Delete')))));
  }

  async function deleteDraft(d) {
    if (!(await confirmDialog({ title: 'Delete this draft?', message: 'This cannot be undone.', ok: 'Delete', danger: true }))) return;
    try {
      await api('DELETE', `/api/drafts/${d.id}`);
      if (state.mode === 'edit-draft' && state.editingId === d.id) resetComposer();
      toast('Draft deleted.');
      loadDrafts();
    } catch (err) { toast(err.message, 'error'); }
  }

  function templateTile({ emoji, title, sub, text, onDelete }) {
    return h('article', { class: 'tile' },
      h('div', { class: 'tile-head' }, h('div', { class: 'tile-emoji' }, emoji),
        h('div', {}, h('div', { class: 'tile-title' }, title), h('div', { class: 'tile-sub' }, sub))),
      h('p', { class: 'tile-text' }, text),
      h('div', { class: 'tile-actions' },
        h('button', { class: 'btn primary sm', onclick: () => useTemplateText(text) }, icon('sparkle'), 'Use template'),
        onDelete ? h('button', { class: 'btn danger sm', onclick: onDelete, title: 'Delete template' }, icon('trash')) : null));
  }

  function renderTemplates() {
    els.builtinTemplates.replaceChildren(...STARTERS.map((t) => templateTile(t)));
    if (!state.templates.length) {
      els.userTemplates.replaceChildren(emptyState('bookmark', 'No saved templates yet',
        'Write a post you will reuse, then click the bookmark button in the editor toolbar.'));
      return;
    }
    els.userTemplates.replaceChildren(...state.templates.map((t) => templateTile({
      emoji: '🔖', title: t.title, sub: `Saved ${fmtRelative(t.created_at)} · ${t.chars.toLocaleString()} chars`, text: t.text,
      onDelete: async () => {
        if (!(await confirmDialog({ title: `Delete “${t.title}”?`, message: 'This removes the template, not any posts.', ok: 'Delete', danger: true }))) return;
        try { await api('DELETE', `/api/templates/${t.id}`); toast('Template deleted.'); loadTemplates(); } catch (err) { toast(err.message, 'error'); }
      },
    })));
  }

  // =====================================================================
  // drawer (post details)
  // =====================================================================
  function openDrawer(id) {
    const p = state.posts.find((x) => x.id === id);
    if (!p) { loadPosts(true).then(() => { if (state.posts.some((x) => x.id === id)) openDrawer(id); }); return; }
    state.drawerId = id;
    renderDrawer(p);
    els.drawerBackdrop.hidden = false;
    els.drawer.classList.add('open');
    els.drawer.setAttribute('aria-hidden', 'false');
    setTimeout(() => els.drawerClose.focus(), 50);
  }

  function closeDrawer() {
    state.drawerId = null;
    els.drawer.classList.remove('open');
    els.drawer.setAttribute('aria-hidden', 'true');
    els.drawerBackdrop.hidden = true;
  }

  function renderDrawer(p) {
    els.drawerTitle.replaceChildren(`Post #${p.id} `, statusBadge(p));
    const facts = [
      ['Scheduled for', fmtDate(p.publish_at)],
      p.published_at ? ['Published', fmtDate(p.published_at)] : null,
      ['Audience', visLabel(p.visibility)],
      ['Length', `${p.chars.toLocaleString()} / ${MAX.toLocaleString()} characters`],
      p.attempts ? ['Attempts', `${p.attempts} of ${(state.status && state.status.max_attempts) || 5}`] : null,
      portfolioEnabled() ? ['Portfolio', portfolioLabel(p) ? portfolioLabel(p)[0] : 'Not on portfolio'] : null,
      p.post_urn ? ['LinkedIn ID', p.post_urn] : null,
    ].filter(Boolean);

    const timeline = [h('li', { class: 'done' }, 'Created', h('small', {}, fmtDate(p.created_at)))];
    if (p.status === 'queued' || p.status === 'publishing') {
      if (p.next_attempt_at) timeline.push(h('li', { class: 'bad' }, `Attempt ${p.attempts} didn't go through`, h('small', {}, p.last_error || '')));
      timeline.push(h('li', { class: 'next' }, p.next_attempt_at ? 'Next try' : 'Goes live', h('small', {}, `${fmtDate(p.next_attempt_at || p.publish_at)} · ${fmtRelative(p.next_attempt_at || p.publish_at)}`)));
    } else if (p.status === 'published') {
      timeline.push(h('li', { class: 'done' }, 'Published on LinkedIn', h('small', {}, fmtDate(p.published_at))));
    } else if (p.status === 'failed') {
      timeline.push(h('li', { class: 'bad' }, 'Failed', h('small', {}, `after ${plural(p.attempts, 'attempt')}`)));
    } else if (p.status === 'cancelled') {
      timeline.push(h('li', {}, 'Cancelled'));
    }

    els.drawerBody.replaceChildren(
      p.status === 'failed' && p.last_error ? h('div', { class: 'error-box' }, p.last_error) : null,
      p.portfolio_error ? h('div', { class: 'error-box soft' }, `Portfolio: ${p.portfolio_error}`) : null,
      drawerGallery(p),
      (p.images || []).some((i) => i.missing) ? h('div', { class: 'error-box soft' }, 'An image file for this post is missing on disk.') : null,
      h('pre', { class: 'full-text' }, p.text),
      h('dl', { class: 'facts' }, facts.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
      h('div', {}, h('div', { class: 'label', style: 'margin-top:0' }, 'History'), h('ul', { class: 'timeline' }, timeline)),
    );

    const b = (label, ic, fn, cls = 'ghost') => h('button', { class: `btn sm ${cls}`, onclick: fn }, icon(ic), label);
    const actions = [];
    if (p.status === 'queued') {
      actions.push(b('Edit', 'compose', () => startEditPost(p), 'primary'));
      actions.push(b('Duplicate', 'copy', () => duplicatePost(p)));
      actions.push(b('Cancel post', 'x', () => postAction(p, 'cancel'), 'danger'));
    } else if (p.status === 'published') {
      if (p.post_url) actions.push(h('a', { class: 'btn sm primary', href: p.post_url, target: '_blank', rel: 'noopener' }, icon('external'), 'View on LinkedIn'));
      actions.push(b('Duplicate', 'copy', () => duplicatePost(p)));
      actions.push(b('Delete from LinkedIn', 'trash', () => postAction(p, 'deleteRemote'), 'danger'));
      actions.push(b('Remove from list', 'x', () => postAction(p, 'remove')));
    } else if (p.status === 'failed') {
      actions.push(b('Try again', 'refresh', () => postAction(p, 'retry'), 'primary'));
      actions.push(b('Duplicate', 'copy', () => duplicatePost(p)));
      actions.push(b('Remove', 'trash', () => postAction(p, 'remove'), 'danger'));
    } else if (p.status === 'cancelled') {
      actions.push(b('Duplicate', 'copy', () => duplicatePost(p), 'primary'));
      actions.push(b('Remove', 'trash', () => postAction(p, 'remove'), 'danger'));
    } else {
      actions.push(h('span', { class: 'muted' }, 'Publishing right now…'));
    }
    if (portfolioEnabled() && p.visibility === 'PUBLIC' && ['queued', 'publishing', 'published'].includes(p.status)) {
      const on = p.portfolio === 'want' || p.portfolio === 'added';
      actions.push(on
        ? b('Remove from portfolio', 'briefcase', () => togglePortfolio(p, false))
        : b('Add to portfolio', 'briefcase', () => togglePortfolio(p, true)));
    }
    els.drawerFoot.replaceChildren(...actions);
  }

  function drawerGallery(p) {
    const imgs = (p.images || []).filter((i) => !i.missing);
    if (!imgs.length) return null;
    return h('div', { class: `drawer-gallery${imgs.length === 1 ? ' single' : ''}` },
      imgs.map((img, n) => h('a', { href: img.url, target: '_blank', rel: 'noopener', title: `Open image ${n + 1} full size` },
        h('img', { src: img.url, alt: img.alt || `Image ${n + 1}`, loading: 'lazy' }))));
  }

  function refreshDrawer() {
    if (state.drawerId == null) return;
    const p = state.posts.find((x) => x.id === state.drawerId);
    if (p) renderDrawer(p); else closeDrawer();
  }

  els.drawerClose.addEventListener('click', closeDrawer);
  els.drawerBackdrop.addEventListener('click', closeDrawer);

  async function postAction(p, kind) {
    const confirms = {
      cancel: { title: 'Cancel this post?', message: "It won't be published. You can duplicate it later if you change your mind.", ok: 'Cancel post', cancel: 'Keep it', danger: true },
      remove: { title: 'Remove from your list?', message: "This only removes it here. It doesn't change anything on LinkedIn.", ok: 'Remove', danger: true },
      deleteRemote: { title: 'Delete from LinkedIn?', message: 'The post will be removed from your LinkedIn profile. This cannot be undone.', ok: 'Delete from LinkedIn', danger: true },
    };
    if (confirms[kind] && !(await confirmDialog(confirms[kind]))) return;
    const calls = {
      cancel: ['POST', `/api/posts/${p.id}/cancel`, 'Post cancelled.'],
      retry: ['POST', `/api/posts/${p.id}/retry`, 'Queued again. It will go out shortly.'],
      remove: ['DELETE', `/api/posts/${p.id}`, 'Removed from your list.'],
      deleteRemote: ['POST', `/api/posts/${p.id}/delete-on-linkedin`, 'Deleted from LinkedIn.'],
    };
    const [method, url, done] = calls[kind];
    try {
      const res = await api(method, url);
      if (state.mode === 'edit-post' && state.editingId === p.id) resetComposer();
      toast(done);
      if (res && res.warning) toast(res.warning, 'error');
      await loadPosts(true);
      if (kind === 'retry') setTimeout(() => loadPosts(true), 4000);
    } catch (err) { toast(err.message, 'error'); }
  }

  async function togglePortfolio(p, show) {
    if (!show && p.portfolio === 'added' && !(await confirmDialog({
      title: 'Remove from your portfolio?', message: 'It stays on LinkedIn; it just won\'t be shown on your portfolio site any more.',
      ok: 'Remove from portfolio', danger: true,
    }))) return;
    try {
      const res = await api('POST', `/api/posts/${p.id}/portfolio`, { show });
      if (res.warning) toast(res.warning, 'error');
      else if (p.status === 'published') toast(show ? 'Adding to your portfolio…' : 'Removing from your portfolio…');
      else toast(show ? 'It will be added to your portfolio once it\'s live.' : 'It won\'t be added to your portfolio.');
      await loadPosts(true);
      if (p.status === 'published') { setTimeout(() => { loadPosts(true); loadStatus(); }, 4000); setTimeout(() => loadPosts(true), 12000); }
    } catch (err) { toast(err.message, 'error'); }
  }

  // =====================================================================
  // portfolio website preview
  // =====================================================================
  // The site is loaded from the *other* loopback name (localhost <-> 127.0.0.1) so it
  // runs as a separate origin: its scripts, theme setting and storage can't touch this app.
  const SITE_BASE = `${location.protocol}//${location.hostname === 'localhost' ? '127.0.0.1' : 'localhost'}:${location.port}`;

  function sitePath(mode) {
    if (mode === 'draft' && state.site.draftPath) return state.site.draftPath;
    return mode === 'scheduled' ? '/site/scheduled/' : '/site/live/';
  }

  function loadSite(force = false) {
    const mode = state.site.mode === 'draft' && !state.site.draftPath ? 'live' : state.site.mode;
    const path = sitePath(mode);
    if (!force && state.site.loaded === path) { renderSiteNote(); return; }
    state.site.loaded = path;
    state.site.info = null;
    els.siteIframe.src = `${SITE_BASE}${path}?r=${Date.now()}#updates`;
    els.siteOpen.href = `${SITE_BASE}${path}#updates`;
    const pf = state.status && state.status.portfolio;
    els.siteUrl.textContent = `${pf && pf.folder ? pf.folder : 'portfolio'} · local preview${mode === 'live' ? '' : mode === 'draft' ? ' + your draft' : ' + scheduled posts'}`;
    renderSiteNote();
  }

  function renderSiteNote() {
    const pf = (state.status && state.status.portfolio) || {};
    const info = state.site.info;
    const mode = state.site.mode;
    let iconName = 'briefcase';
    let text;
    if (mode === 'draft') {
      text = 'Your post from the editor is shown as a card at the top of “Lately” (dashed outline). Nothing is saved, published or pushed.';
      iconName = 'compose';
    } else if (mode === 'scheduled') {
      text = 'Adds the scheduled posts you ticked for the portfolio, as they will look once published (dashed outline = not live yet).';
      iconName = 'clock';
    } else {
      text = `Your local portfolio folder${pf.folder ? ` (${pf.folder})` : ''}, exactly what visitors will see after the next push.`;
      if (pf.unpushed) text += ` ${plural(pf.unpushed, 'change')} not on GitHub yet.`;
    }
    const children = [icon(iconName), h('span', { class: 'grow' }, text)];
    const warn = info && !info.updatesVisible;
    if (warn) {
      children.push(h('span', {}, 'The “Lately” section is hidden because it has no updates yet.'));
      children.push(h('button', { class: 'btn sm primary', onclick: () => { showView('compose'); els.text.focus(); } }, icon('compose'), 'Write one and preview it'));
    } else if (mode === 'draft') {
      children.push(h('button', { class: 'btn sm ghost', onclick: () => { showView('compose'); els.text.focus(); } }, icon('left'), 'Back to the editor'));
    }
    els.siteNote.className = `site-note${warn ? ' warn' : ''}`;
    els.siteNote.replaceChildren(...children);
  }

  async function previewOnPortfolio() {
    const text = els.text.value.trim();
    if (!text) { toast('Write something first, then preview it on your portfolio.', 'error'); els.text.focus(); return; }
    if (text.length > MAX) { toast(`The post is over ${MAX.toLocaleString()} characters.`, 'error'); return; }
    const fd = new FormData();
    fd.append('text', els.text.value);
    fd.append('when', state.whenNow ? 'now' : els.when.value);
    fd.append('visibility', visibility());
    try {
      // Previews are built from uploads only, so images already on the server are fetched and re-sent.
      const items = [];
      for (const [n, it] of state.images.entries()) {
        items.push(it.kind === 'new' ? it : { kind: 'new', file: await imageUrlToFile(it.url, `preview-${n + 1}`), alt: it.alt });
      }
      appendImages(fd, items);
      const res = await api('POST', '/api/portfolio/preview', fd);
      state.site.draftPath = res.path;
      els.siteDraftOption.hidden = false;
      setSiteMode('draft');
      showView('portfolio');
      loadSite(true);
      if (visibility() !== 'PUBLIC') toast('Heads up: Connections-only posts can’t actually go on your portfolio.', 'error');
    } catch (err) { toast(err.message, 'error'); }
  }

  function setSiteMode(mode) {
    state.site.mode = mode;
    const radio = $(`input[name="site-mode"][value="${mode}"]`);
    if (radio) radio.checked = true;
  }

  $$('input[name="site-mode"]').forEach((r) => r.addEventListener('change', () => { state.site.mode = r.value; loadSite(true); }));
  $$('input[name="site-device"]').forEach((r) => r.addEventListener('change', () => {
    state.site.device = r.value;
    els.siteFrame.className = `site-frame ${r.value === 'desktop' ? '' : r.value}`.trim();
  }));
  els.siteReload.addEventListener('click', () => loadSite(true));
  els.sitePreviewBtn.addEventListener('click', previewOnPortfolio);
  window.addEventListener('message', (e) => {
    if (e.origin !== SITE_BASE || !e.data || e.data.type !== 'ps-site') return;
    state.site.info = { updatesVisible: !!e.data.updatesVisible, count: Number(e.data.count) || 0 };
    renderSiteNote();
  });

  function renderPortfolioCard(pf) {
    const enabled = !!(pf && pf.enabled);
    els.portfolioCard.hidden = !enabled;
    els.navPortfolio.hidden = !enabled;
    els.sitePreviewBtn.hidden = !enabled;
    if (!enabled && state.view === 'portfolio') showView('compose');
    if (!enabled) return;
    const title = $('.status-title', els.portfolioCard);
    const sub = $('.status-sub', els.portfolioCard);
    title.textContent = `Portfolio · ${pf.folder}`;
    if (pf.last_error) {
      els.portfolioCard.className = 'status-card err';
      sub.textContent = 'Not updated. Open a post for details';
      els.portfolioCard.title = pf.last_error;
    } else if (pf.unpushed) {
      els.portfolioCard.className = 'status-card warn';
      sub.textContent = pf.auto_push ? `${plural(pf.unpushed, 'update')} waiting to push` : `${plural(pf.unpushed, 'commit')} to push yourself`;
      els.portfolioCard.title = '';
    } else {
      els.portfolioCard.className = 'status-card on';
      sub.textContent = pf.last_sync ? 'Up to date on GitHub' : 'Connected';
      els.portfolioCard.title = pf.last_sync ? `Last checked ${new Date(pf.last_sync).toLocaleTimeString()}` : '';
    }
  }

  // =====================================================================
  // status, login, banner
  // =====================================================================
  async function startLogin() {
    try {
      await api('POST', '/api/login');
      toast('A LinkedIn tab is opening. Click “Allow” there.');
      loadStatus();
    } catch (err) { toast(err.message, 'error'); }
  }
  els.loginBtn.addEventListener('click', startLogin);

  function renderBanner(message, kind, { login = false, link = null } = {}) {
    if (!message) { els.banner.hidden = true; return; }
    els.banner.hidden = false;
    els.banner.className = `banner ${kind}`;
    $('.banner-text', els.banner).textContent = message;
    const actions = [];
    if (link) actions.push(h('a', { href: link, target: '_blank', rel: 'noopener' }, 'Open the login page'));
    if (login) actions.push(h('button', { class: 'btn sm primary', onclick: startLogin }, icon('login'), 'Log in with LinkedIn'));
    $('.banner-actions', els.banner).replaceChildren(...actions);
  }

  async function loadStatus() {
    let s;
    try { s = await api('GET', '/api/status'); } catch (err) {
      els.publisherCard.className = 'status-card err';
      $('.status-title', els.publisherCard).textContent = 'Not connected';
      $('.status-sub', els.publisherCard).textContent = 'Is the terminal still open?';
      renderBanner(err.message, 'err');
      return;
    }
    const first = !state.status;
    const wasLoggingIn = state.status && state.status.login.in_progress;
    state.status = s;
    const a = s.account;
    const p = s.publisher;

    // account card
    const name = (a && a.name) || (a ? 'Logged in' : 'Not logged in');
    els.accountAvatar.textContent = a && a.name ? a.name.trim().charAt(0).toUpperCase() : '?';
    els.accountName.textContent = name;
    const pct = a ? Math.max(0, Math.min(100, (a.days_left / 60) * 100)) : 0;
    els.accountMeter.style.width = `${a && a.expired && !a.refreshable ? 100 : pct}%`;
    let meterCls = '';
    if (!a || (a.expired && !a.refreshable)) {
      els.accountSub.textContent = a ? 'Login expired' : 'Log in to start posting';
      meterCls = 'err';
    } else if (a.refreshable) {
      els.accountSub.textContent = 'Login renews automatically';
    } else {
      els.accountSub.textContent = `Login valid ${plural(a.days_left, 'more day')}`;
      if (a.days_left <= 7) meterCls = 'warn';
    }
    els.accountMeter.className = meterCls;
    els.loginBtn.hidden = !(!a || (a.expired && !a.refreshable) || (!a.refreshable && a.days_left <= 7));

    // publisher card
    const title = $('.status-title', els.publisherCard);
    const sub = $('.status-sub', els.publisherCard);
    if (!p) {
      els.publisherCard.className = 'status-card';
      title.textContent = 'Auto-publish off';
      sub.textContent = 'Run “worker” to publish';
    } else if (p.last_error) {
      els.publisherCard.className = 'status-card err';
      title.textContent = 'Publishing paused';
      sub.textContent = 'See the message at the top';
    } else {
      els.publisherCard.className = 'status-card on';
      title.textContent = 'Auto-publish on';
      sub.textContent = p.last_run ? `Checked ${new Date(p.last_run).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })}` : 'Starting…';
    }

    // banner
    const login = s.login;
    if (login.in_progress) {
      renderBanner('Finish logging in on the LinkedIn tab that opened. This page will update by itself.', 'info', { link: login.url });
    } else if (login.error) {
      renderBanner(`Login didn't finish: ${login.error}`, 'err', { login: true });
    } else if (!a) {
      renderBanner("You're not logged in to LinkedIn yet, so scheduled posts can't go out.", 'warn', { login: true });
    } else if (a.expired && !a.refreshable) {
      renderBanner('Your LinkedIn login has expired. Your posts are safe and waiting; log in again to send them.', 'err', { login: true });
    } else if (p && p.last_error) {
      renderBanner(p.last_error, 'err', { login: /login/i.test(p.last_error) });
    } else if (!a.refreshable && a.days_left <= 7) {
      renderBanner(`Your LinkedIn login expires in ${plural(a.days_left, 'day')}. Log in again before then so posts keep going out.`, 'warn', { login: true });
    } else if (s.portfolio && s.portfolio.last_error) {
      renderBanner(`Portfolio not updated: ${s.portfolio.last_error}`, 'warn');
    } else {
      renderBanner(null);
    }

    renderPortfolioCard(s.portfolio);
    if (first) { updatePortfolioRow(); updatePreview(); restorePortfolioFlag(); }
    if (login.in_progress && !state.loginWatch) state.loginWatch = setInterval(loadStatus, 2000);
    if (!login.in_progress && state.loginWatch) { clearInterval(state.loginWatch); state.loginWatch = null; }
    if (wasLoggingIn && !login.in_progress && a && !a.expired) { toast(`Logged in as ${a.name || 'you'}.`); updatePreview(); }
  }

  // =====================================================================
  // data loading
  // =====================================================================
  async function loadPosts(force = false) {
    try {
      const data = await api('GET', '/api/posts');
      const key = JSON.stringify(data.posts);
      if (!force && key === state.postsKey) return;
      state.postsKey = key;
      state.posts = data.posts;
      renderStats();
      renderUpcoming();
      if (state.view === 'posts') renderPostsList();
      if (state.view === 'calendar') renderCalendar();
      refreshDrawer();
    } catch (err) { console.warn(err); }
  }

  async function loadDrafts() {
    try {
      state.drafts = (await api('GET', '/api/drafts')).drafts;
      renderStats();
      if (state.view === 'drafts') renderDrafts();
    } catch (err) { console.warn(err); }
  }

  async function loadTemplates() {
    try {
      state.templates = (await api('GET', '/api/templates')).templates;
      if (state.view === 'templates') renderTemplates();
    } catch (err) { console.warn(err); }
  }

  // =====================================================================
  // global keys & init
  // =====================================================================
  document.addEventListener('keydown', (e) => {
    if (!els.modal.hidden) return;
    if (e.key === 'Escape') {
      if (!els.emojiPop.hidden) els.emojiPop.hidden = true;
      else if (state.drawerId != null) closeDrawer();
      return;
    }
    if (state.view !== 'compose') return;
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); submitComposer(); }
    if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S') && state.mode !== 'edit-post') { e.preventDefault(); saveDraft(); }
  });

  function restoreAutosave() {
    let data = null;
    try { data = JSON.parse(localStorage.getItem(AUTOSAVE_KEY) || 'null'); } catch { data = null; }
    if (!data || !data.text || !data.text.trim()) return;
    els.text.value = data.text;
    $(`input[name="visibility"][value="${data.visibility === 'CONNECTIONS' ? 'CONNECTIONS' : 'PUBLIC'}"]`).checked = true;
    els.portfolioCheck.checked = !!data.portfolio;
    if (data.whenNow) setWhen('now');
    else if (data.when && new Date(data.when) > new Date()) setWhenDate(new Date(data.when));
    onTextChanged();
    els.autosave.textContent = 'Restored from this device';
    toast('Restored the post you were writing.');
  }

  // The checkbox only exists once /api/status says the portfolio is set up; re-apply
  // an autosaved tick at that point so it isn't lost on refresh.
  function restorePortfolioFlag() {
    if (state.mode !== 'new') return;
    try {
      const data = JSON.parse(localStorage.getItem(AUTOSAVE_KEY) || 'null');
      if (data && data.portfolio) { els.portfolioCheck.checked = true; updateWhenSummary(); }
    } catch { /* ignore */ }
  }

  applyTheme(currentTheme());
  refreshChips();
  resetComposer();
  restoreAutosave();
  loadStatus();
  loadPosts(true);
  loadDrafts();
  loadTemplates();
  setInterval(() => { loadStatus(); loadPosts(); }, 10000);
  setInterval(() => {
    refreshChips();
    renderStats();
    renderUpcoming();
    updateWhenSummary();
    if (state.view === 'posts') renderPostsList();
    if (state.view === 'calendar') renderCalendar();
  }, 30000);
})();
