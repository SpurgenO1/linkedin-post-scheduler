(() => {
  'use strict';

  const MAX = Number(document.body.dataset.maxChars) || 3000;
  const CSRF = document.querySelector('meta[name="csrf-token"]').content;
  const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif'];
  const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const els = {
    form: $('#composer'), title: $('#composer-title'), text: $('#text'), counter: $('#counter'),
    file: $('#image'), dropzone: $('#dropzone'), dzEmpty: $('.dz-empty'), dzPreview: $('.dz-preview'),
    dzImg: $('.dz-preview img'), removeImage: $('.remove-image'), altWrap: $('#alt-wrap'), alt: $('#alt'),
    when: $('#when'), whenHint: $('#when-hint'), chips: $$('.chip[data-when]'),
    submit: $('#submit'), cancelEdit: $('#cancel-edit'),
    pvAvatar: $('#pv-avatar'), pvName: $('#pv-name'), pvMeta: $('#pv-meta'), pvText: $('#pv-text'), pvImage: $('#pv-image'),
    posts: $('#posts'), empty: $('#empty'), tabs: $$('.tab'),
    banner: $('#banner'), publisher: $('#publisher-status'), account: $('#account'), toast: $('#toast'),
  };

  const state = {
    posts: [], postsKey: '', filter: 'upcoming',
    editing: null,          // post being edited, or null
    imageFile: null,        // newly chosen File
    imageUrl: null,         // existing server image (when editing)
    imageRemoved: false,    // user removed the existing image
    objectUrl: null,
    whenNow: false,
    status: null,
  };

  // ---------- helpers ----------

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

  async function api(method, url, body) {
    const opts = { method, headers: {} };
    if (method !== 'GET') opts.headers['X-CSRF-Token'] = CSRF;
    if (body) opts.body = body;
    let res;
    try {
      res = await fetch(url, opts);
    } catch {
      throw new Error('Can\'t reach the scheduler. Is the terminal window still running?');
    }
    let data = null;
    try { data = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `Request failed (HTTP ${res.status})`);
    return data;
  }

  let toastTimer;
  function toast(message, kind = 'ok') {
    els.toast.textContent = message;
    els.toast.className = `toast show ${kind === 'error' ? 'error' : ''}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.className = 'toast'; }, kind === 'error' ? 6000 : 3500);
  }

  const pad = (n) => String(n).padStart(2, '0');
  const toLocalInput = (d) =>
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

  function fmtDate(iso) {
    const d = new Date(iso);
    const sameYear = d.getFullYear() === new Date().getFullYear();
    return d.toLocaleString(undefined, {
      weekday: 'short', day: 'numeric', month: 'short', year: sameYear ? undefined : 'numeric',
      hour: '2-digit', minute: '2-digit',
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

  const visibilityLabel = (v) => (v === 'CONNECTIONS' ? 'Connections only' : 'Anyone');

  // ---------- composer ----------

  function updateCounter() {
    const n = els.text.value.trim().length; // UTF-16 units, same as the server's count
    els.counter.textContent = `${n.toLocaleString()} / ${MAX.toLocaleString()}`;
    els.counter.classList.toggle('over', n > MAX);
    els.counter.classList.toggle('near', n > MAX * 0.9 && n <= MAX);
    els.submit.disabled = n > MAX;
  }

  function currentImageSrc() {
    if (state.imageFile) return state.objectUrl;
    if (state.imageUrl && !state.imageRemoved) return state.imageUrl;
    return null;
  }

  function showImage() {
    const src = currentImageSrc();
    els.dzEmpty.hidden = !!src;
    els.dzPreview.hidden = !src;
    els.altWrap.hidden = !src;
    if (src) els.dzImg.src = src; else els.dzImg.removeAttribute('src');
    updatePreview();
  }

  function setImage(file) {
    if (!IMAGE_TYPES.includes(file.type)) {
      toast('Use a PNG, JPG or GIF. For a PDF certificate, press Win+Shift+S, select it, then Ctrl+V here.', 'error');
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) { toast('That image is larger than 10 MB.', 'error'); return; }
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.imageFile = file;
    state.objectUrl = URL.createObjectURL(file);
    showImage();
  }

  function clearImage() {
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = null;
    if (!state.imageFile && state.imageUrl) state.imageRemoved = true;
    state.imageFile = null;
    els.file.value = '';
    showImage();
  }

  function highlightChip(mode) {
    els.chips.forEach((c) => c.classList.toggle('active', c.dataset.when === mode));
  }

  function setWhen(mode) {
    const d = new Date();
    if (mode === '+60') d.setTime(d.getTime() + 60 * 60 * 1000);
    if (mode.startsWith('tomorrow-')) { d.setDate(d.getDate() + 1); d.setHours(Number(mode.split('-')[1]), 0, 0, 0); }
    state.whenNow = mode === 'now';
    els.when.value = toLocalInput(d);
    highlightChip(mode);
    updatePreview();
  }

  function whenDescription() {
    if (state.whenNow) return 'Posts right away';
    if (!els.when.value) return 'Pick a time';
    const iso = new Date(els.when.value).toISOString();
    return `${fmtDate(iso)} · ${fmtRelative(iso)}`;
  }

  function updatePreview() {
    const account = state.status && state.status.account;
    const name = (account && account.name) || 'You';
    els.pvName.textContent = name;
    els.pvAvatar.textContent = name.trim().charAt(0).toUpperCase() || '?';
    const visibility = $('input[name="visibility"]:checked').value;
    els.pvMeta.textContent = `${visibilityLabel(visibility)} · ${whenDescription()}`;
    els.whenHint.textContent = state.whenNow ? 'Posts as soon as you click the button' :
      (els.when.value ? fmtRelative(new Date(els.when.value).toISOString()) : '');

    const text = els.text.value.trim();
    els.pvText.textContent = text || 'Your post text will appear here.';
    els.pvText.classList.toggle('placeholder', !text);

    const src = currentImageSrc();
    els.pvImage.hidden = !src;
    if (src) { els.pvImage.src = src; els.pvImage.alt = els.alt.value; } else els.pvImage.removeAttribute('src');
  }

  function resetComposer() {
    if (state.editing) {
      const li = $(`.post[data-id="${state.editing.id}"]`);
      if (li) li.classList.remove('editing');
    }
    state.editing = null;
    state.imageUrl = null;
    state.imageRemoved = false;
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = null;
    state.imageFile = null;
    els.file.value = '';
    els.text.value = '';
    els.alt.value = '';
    $('input[name="visibility"][value="PUBLIC"]').checked = true;
    els.title.textContent = 'New post';
    els.submit.textContent = 'Schedule post';
    els.cancelEdit.hidden = true;
    setWhen('tomorrow-9');
    showImage();
    updateCounter();
  }

  function startEdit(post) {
    resetComposer();
    state.editing = post;
    els.text.value = post.text;
    $(`input[name="visibility"][value="${post.visibility}"]`).checked = true;
    const at = new Date(post.publish_at);
    state.whenNow = false;
    highlightChip(null);
    els.when.value = toLocalInput(at < new Date() ? new Date(Date.now() + 5 * 60 * 1000) : at);
    state.imageUrl = post.image_missing ? null : post.image_url;
    els.alt.value = post.alt_text || '';
    els.title.textContent = `Edit post #${post.id}`;
    els.submit.textContent = 'Save changes';
    els.cancelEdit.hidden = false;
    showImage();
    updateCounter();
    renderPosts(true);
    els.form.closest('.card').scrollIntoView({ behavior: 'smooth', block: 'start' });
    els.text.focus({ preventScroll: true });
  }

  async function submitComposer(event) {
    event.preventDefault();
    const text = els.text.value.trim();
    if (!text) { toast('Write something first.', 'error'); els.text.focus(); return; }
    if (text.length > MAX) { toast(`The post is over ${MAX.toLocaleString()} characters.`, 'error'); return; }
    const when = state.whenNow ? 'now' : els.when.value;
    if (!when) { toast('Pick when the post should go out.', 'error'); els.when.focus(); return; }
    if (!state.whenNow && new Date(when) <= new Date()) {
      toast('That time has already passed. Pick a later time or choose "Now".', 'error'); return;
    }

    const fd = new FormData();
    fd.append('text', els.text.value);
    fd.append('when', when);
    fd.append('visibility', $('input[name="visibility"]:checked').value);
    if (currentImageSrc()) fd.append('alt_text', els.alt.value);
    if (state.imageFile) fd.append('image', state.imageFile, state.imageFile.name || 'image.png');
    if (state.editing && state.imageRemoved && !state.imageFile) fd.append('remove_image', '1');

    const editing = state.editing;
    const posting = state.whenNow;
    els.submit.disabled = true;
    els.submit.textContent = editing ? 'Saving…' : 'Scheduling…';
    try {
      const res = editing
        ? await api('PUT', `/api/posts/${editing.id}`, fd)
        : await api('POST', '/api/posts', fd);
      toast(editing ? 'Changes saved.' :
        posting ? 'Sending to LinkedIn now. Watch the list below.' : `Scheduled for ${fmtDate(res.post.publish_at)}.`);
      resetComposer();
      setFilter('upcoming');
      await loadPosts();
      if (posting) setTimeout(loadPosts, 4000);
    } catch (err) {
      toast(err.message, 'error');
      els.submit.textContent = editing ? 'Save changes' : 'Schedule post';
    } finally {
      updateCounter();
      if (!state.editing) els.submit.textContent = 'Schedule post';
    }
  }

  // ---------- post list ----------

  const STATUS_LABEL = { queued: 'Scheduled', publishing: 'Publishing', published: 'Published', failed: 'Failed', cancelled: 'Cancelled' };

  function filtered() {
    const by = (key, dir = 1) => (a, b) => dir * ((a[key] || '').localeCompare(b[key] || ''));
    const p = state.posts;
    switch (state.filter) {
      case 'upcoming': return p.filter((x) => x.status === 'queued' || x.status === 'publishing').sort(by('publish_at'));
      case 'published': return p.filter((x) => x.status === 'published').sort(by('published_at', -1));
      case 'failed': return p.filter((x) => x.status === 'failed').sort(by('publish_at', -1));
      default: return [...p].sort(by('publish_at', -1));
    }
  }

  async function act(post, kind) {
    const confirms = {
      cancel: `Cancel post #${post.id}? It won't be published.`,
      remove: 'Remove this from your list? This doesn\'t touch LinkedIn.',
      deleteRemote: 'Delete this post from LinkedIn? This can\'t be undone.',
    };
    if (confirms[kind] && !window.confirm(confirms[kind])) return;
    const calls = {
      cancel: ['POST', `/api/posts/${post.id}/cancel`, 'Post cancelled.'],
      retry: ['POST', `/api/posts/${post.id}/retry`, 'Queued again; it will go out shortly.'],
      remove: ['DELETE', `/api/posts/${post.id}`, 'Removed from your list.'],
      deleteRemote: ['POST', `/api/posts/${post.id}/delete-on-linkedin`, 'Deleted from LinkedIn.'],
    };
    const [method, url, done] = calls[kind];
    try {
      await api(method, url);
      if (state.editing && state.editing.id === post.id) resetComposer();
      toast(done);
      await loadPosts();
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderPost(p) {
    const btn = (label, kind, cls = 'ghost') =>
      h('button', { type: 'button', class: `btn small ${cls}`, onclick: () => act(p, kind) }, label);

    let when;
    if (p.status === 'published') when = ['Published ', h('strong', {}, fmtDate(p.published_at))];
    else if (p.status === 'queued' || p.status === 'publishing') {
      when = [h('strong', {}, fmtDate(p.publish_at)), ` · ${fmtRelative(p.publish_at)}`];
    } else when = ['Was due ', fmtDate(p.publish_at)];

    const actions = [];
    if (p.status === 'queued') {
      actions.push(h('button', { type: 'button', class: 'btn small ghost', onclick: () => startEdit(p) }, 'Edit'));
      actions.push(btn('Cancel', 'cancel', 'danger'));
    } else if (p.status === 'published') {
      if (p.post_url) actions.push(h('a', { class: 'btn small ghost', href: p.post_url, target: '_blank', rel: 'noopener' }, 'View on LinkedIn ↗'));
      actions.push(btn('Delete from LinkedIn', 'deleteRemote', 'danger'));
      actions.push(btn('Remove from list', 'remove'));
    } else if (p.status === 'failed') {
      actions.push(btn('Try again', 'retry', 'ghost'));
      actions.push(btn('Remove', 'remove'));
    } else if (p.status === 'cancelled') {
      actions.push(btn('Remove', 'remove'));
    }

    let note = null;
    if (p.status === 'failed' && p.last_error) note = h('div', { class: 'post-error' }, p.last_error);
    else if (p.status === 'queued' && p.next_attempt_at) {
      note = h('div', { class: 'post-error soft' },
        `Attempt ${p.attempts} didn't go through; trying again ${fmtRelative(p.next_attempt_at)}. ${p.last_error || ''}`);
    }

    let thumb = null;
    if (p.image_url) {
      thumb = p.image_missing
        ? h('div', { class: 'thumb missing' }, 'Image file missing')
        : h('img', { class: 'thumb', src: p.image_url, alt: p.alt_text || '', loading: 'lazy' });
    }

    const editing = state.editing && state.editing.id === p.id;
    return h('li', { class: `post${editing ? ' editing' : ''}`, 'data-id': p.id },
      thumb,
      h('div', { class: 'post-body' },
        h('div', { class: 'post-meta' },
          h('span', { class: `badge ${p.status}` }, p.status === 'queued' && p.attempts ? 'Retrying' : STATUS_LABEL[p.status]),
          h('span', {}, ...when),
          h('span', {}, `· ${visibilityLabel(p.visibility)}`),
          h('span', {}, `· #${p.id}`)),
        h('p', { class: 'excerpt' }, p.text),
        note,
        actions.length ? h('div', { class: 'post-actions' }, actions) : null));
  }

  const EMPTY_TEXT = {
    upcoming: 'Nothing scheduled. Write a post above to get started.',
    published: 'Nothing published from here yet.',
    failed: 'No failed posts.',
    all: 'No posts yet.',
  };

  function renderPosts(force = false) {
    const key = JSON.stringify(state.posts) + state.filter + (state.editing ? state.editing.id : '');
    if (!force && key === state.postsKey) return;
    state.postsKey = key;

    const counts = { upcoming: 0, published: 0, failed: 0 };
    for (const p of state.posts) {
      if (p.status === 'queued' || p.status === 'publishing') counts.upcoming++;
      else if (p.status === 'published') counts.published++;
      else if (p.status === 'failed') counts.failed++;
    }
    for (const [k, v] of Object.entries(counts)) $(`#count-${k}`).textContent = v || '';

    const list = filtered();
    els.posts.replaceChildren(...list.map(renderPost));
    els.empty.hidden = list.length > 0;
    els.empty.textContent = EMPTY_TEXT[state.filter];
  }

  function setFilter(filter) {
    state.filter = filter;
    els.tabs.forEach((t) => {
      const on = t.dataset.filter === filter;
      t.classList.toggle('active', on);
      t.setAttribute('aria-selected', on);
    });
    renderPosts(true);
  }

  async function loadPosts() {
    try {
      const data = await api('GET', '/api/posts');
      state.posts = data.posts;
      renderPosts();
    } catch (err) {
      console.warn(err);
    }
  }

  // ---------- status, login, banner ----------

  async function startLogin() {
    try {
      const res = await api('POST', '/api/login');
      toast('A LinkedIn tab is opening. Click "Allow" there.');
      state.loginUrl = res.url;
      loadStatus();
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderBanner(message, kind, { login = false, link = null } = {}) {
    if (!message) { els.banner.hidden = true; return; }
    els.banner.hidden = false;
    els.banner.className = `banner ${kind}`;
    $('.banner-text', els.banner).textContent = message;
    const actions = [];
    if (link) actions.push(h('a', { href: link, target: '_blank', rel: 'noopener' }, 'Open the login page'));
    if (login) actions.push(h('button', { type: 'button', class: 'btn small primary', onclick: startLogin }, 'Log in with LinkedIn'));
    $('.banner-actions', els.banner).replaceChildren(...actions);
  }

  let fastPoll = null;
  async function loadStatus() {
    let s;
    try {
      s = await api('GET', '/api/status');
    } catch (err) {
      els.publisher.className = 'pill err';
      $('.pill-label', els.publisher).textContent = 'Not connected';
      renderBanner(err.message, 'err');
      return;
    }
    const firstLoad = !state.status;
    state.status = s;
    const a = s.account;
    const p = s.publisher;

    // account pill
    els.account.className = 'pill';
    if (!a) {
      els.account.textContent = 'Not logged in';
      els.account.classList.add('warn');
    } else if (a.expired && !a.refreshable) {
      els.account.textContent = `${a.name || 'You'} · login expired`;
      els.account.classList.add('err');
    } else {
      els.account.textContent = `${a.name || 'You'} · login valid ${a.days_left} day${a.days_left === 1 ? '' : 's'}`;
      if (!a.refreshable && a.days_left <= 7) els.account.classList.add('warn');
    }

    // publisher pill
    const label = $('.pill-label', els.publisher);
    if (!p) {
      els.publisher.className = 'pill';
      label.textContent = 'Auto-publish off';
      els.publisher.title = 'Started with --no-publisher; run "worker" in a terminal to publish.';
    } else if (p.last_error) {
      els.publisher.className = 'pill err';
      label.textContent = 'Publishing paused';
      els.publisher.title = p.last_error;
    } else {
      els.publisher.className = 'pill on';
      label.textContent = 'Auto-publish on';
      els.publisher.title = p.last_run ? `Last checked ${new Date(p.last_run).toLocaleTimeString()}` : 'Starting…';
    }

    // banner (most important message wins)
    const login = s.login;
    if (login.in_progress) {
      renderBanner('Finish logging in on the LinkedIn tab that opened. This page updates by itself.', 'info', { link: login.url });
    } else if (login.error) {
      renderBanner(`Login didn't finish: ${login.error}`, 'err', { login: true });
    } else if (!a) {
      renderBanner('You\'re not logged in to LinkedIn yet, so scheduled posts can\'t go out.', 'warn', { login: true });
    } else if (a.expired && !a.refreshable) {
      renderBanner('Your LinkedIn login has expired. Your posts are safe and waiting; log in again to send them.', 'err', { login: true });
    } else if (p && p.last_error) {
      renderBanner(p.last_error, 'err', { login: /login/i.test(p.last_error) });
    } else if (!a.refreshable && a.days_left <= 7) {
      renderBanner(`Your LinkedIn login expires in ${a.days_left} day${a.days_left === 1 ? '' : 's'}. Log in again before then so posts keep going out.`, 'warn', { login: true });
    } else {
      renderBanner(null);
    }

    if (firstLoad) updatePreview();
    if (login.in_progress && !fastPoll) {
      fastPoll = setInterval(loadStatus, 2000);
    } else if (!login.in_progress && fastPoll) {
      clearInterval(fastPoll);
      fastPoll = null;
      if (a && !a.expired) toast(`Logged in as ${a.name || 'you'}.`);
    }
  }

  // ---------- wiring ----------

  els.text.addEventListener('input', () => { updateCounter(); updatePreview(); });
  els.alt.addEventListener('input', updatePreview);
  $$('input[name="visibility"]').forEach((r) => r.addEventListener('change', updatePreview));
  els.when.addEventListener('input', () => { state.whenNow = false; highlightChip(null); updatePreview(); });
  els.chips.forEach((c) => c.addEventListener('click', () => setWhen(c.dataset.when)));
  els.form.addEventListener('submit', submitComposer);
  els.cancelEdit.addEventListener('click', () => { resetComposer(); renderPosts(true); });
  els.tabs.forEach((t) => t.addEventListener('click', () => setFilter(t.dataset.filter)));

  els.dropzone.addEventListener('click', (e) => { if (!e.target.closest('.remove-image')) els.file.click(); });
  els.dropzone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); els.file.click(); }
  });
  ['dragenter', 'dragover'].forEach((t) => els.dropzone.addEventListener(t, (e) => {
    e.preventDefault(); els.dropzone.classList.add('drag');
  }));
  ['dragleave', 'drop'].forEach((t) => els.dropzone.addEventListener(t, (e) => {
    e.preventDefault(); els.dropzone.classList.remove('drag');
  }));
  els.dropzone.addEventListener('drop', (e) => { const f = e.dataTransfer.files[0]; if (f) setImage(f); });
  els.file.addEventListener('change', () => { if (els.file.files[0]) setImage(els.file.files[0]); });
  els.removeImage.addEventListener('click', (e) => { e.stopPropagation(); clearImage(); });

  // Paste a screenshot (e.g. Win+Shift+S of a PDF certificate) straight into the page.
  document.addEventListener('paste', (e) => {
    const item = [...(e.clipboardData ? e.clipboardData.items : [])].find((i) => i.kind === 'file' && i.type.startsWith('image/'));
    if (!item) return;
    e.preventDefault();
    const blob = item.getAsFile();
    const ext = blob.type === 'image/jpeg' ? 'jpg' : blob.type === 'image/gif' ? 'gif' : 'png';
    setImage(new File([blob], `pasted.${ext}`, { type: blob.type }));
    toast('Image pasted.');
  });

  setInterval(() => { els.when.min = toLocalInput(new Date()); }, 30000);
  els.when.min = toLocalInput(new Date());

  resetComposer();
  loadStatus();
  loadPosts();
  setInterval(() => { loadStatus(); loadPosts(); }, 10000);
  setInterval(() => { renderPosts(true); updatePreview(); }, 60000); // keep "in 2 hours" labels fresh
})();
