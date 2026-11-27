/* Favo 3D Vigia — JS mínimo: atualiza o painel ao vivo e salva as configurações pela API. */
(() => {
  'use strict';
  const T = window.T || {};
  const LANG = document.documentElement.lang || 'pt-BR';
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const tr = (key, vars = {}) => String(T[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => (vars[k] ?? ''));

  async function api(method, url, body) {
    const opt = { method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    const r = await fetch(url, opt);
    let data = null;
    try { data = await r.json(); } catch (_) { /* sem corpo */ }
    if (!r.ok) {
      const d = data && data.detail;
      throw new Error(typeof d === 'string' ? d : (d ? JSON.stringify(d) : r.statusText));
    }
    return data;
  }

  function setMsg(el, text, kind) {
    if (!el) return;
    el.textContent = text || '';
    el.className = 'msg' + (kind ? ' ' + kind : '');
  }

  function fmtDuration(seconds) {
    if (!seconds || seconds < 60) return tr('time.now');
    const m = Math.floor(seconds / 60);
    const h = Math.floor(m / 60);
    return h ? tr('time.h', { h, m: String(m % 60).padStart(2, '0') }) : tr('time.min', { n: m });
  }

  function etaText(eta) {
    if (!eta) return '';
    if (eta.remaining == null) return eta.calculating ? tr('panel.eta_calc') : '';
    if (eta.remaining < 60) return tr('panel.eta_soon');
    const time = fmtDuration(eta.remaining);
    return eta.finish_at ? tr('panel.eta', { time, at: fmtTime(eta.finish_at) }) : tr('panel.eta_paused', { time });
  }

  function fmtTime(ts) {
    const d = new Date(ts * 1000);
    const sameDay = d.toDateString() === new Date().toDateString();
    return sameDay
      ? d.toLocaleTimeString(LANG, { hour: '2-digit', minute: '2-digit' })
      : d.toLocaleString(LANG, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  function eventText(ev) {
    const data = Object.assign({ file: '', printer: '—' }, ev.data || {});
    if (data.by) data.by = T['by.' + data.by] || data.by;
    if (data.setting) data.setting = T['adj.' + data.setting] || data.setting;
    if (data.calibration) data.calibration = T['cal.' + data.calibration] || data.calibration;
    return tr('event.' + ev.kind, data);
  }

  const temp = (v, target) => (v == null ? '—' : `${Math.round(v)} / ${Math.round(target || 0)} °C`);
  const printerState = (p) => (!p.configured ? 'unconfigured' : (!p.online || !p.status) ? 'offline' : p.status.state);

  function confirmDialog(dialog, text) {
    return new Promise((resolve) => {
      $('p', dialog).textContent = text;
      dialog.returnValue = '';
      dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
      dialog.showModal();
    });
  }

  // ---------------------------------------------------------------- painel
  function initPanel() {
    const container = $('#printers');
    const tpl = $('#printer-tpl');
    const chips = $('#printer-chips');
    const blocks = new Map();
    const dialog = $('#cancel-dialog');
    let cancelTarget = null;

    function role(block, name) { return $(`[data-role="${name}"]`, block.el); }

    function createBlock(id) {
      const el = tpl.content.firstElementChild.cloneNode(true);
      el.id = 'p-' + id;
      const block = { id, el, current: null, tiles: new Map(), view: loadView(id), lastP: null, viewsSig: '' };
      $('[data-role="camera-setup"]', el).href = `/configuracoes#editar-${id}`;
      bindCalib(block);
      for (const btn of $$('[data-act]', el)) {
        btn.addEventListener('click', () => {
          const act = btn.dataset.act;
          if (act === 'cancelar') {
            cancelTarget = block;
            $('#cancel-file').textContent = [block.current.name, block.current.file].filter(Boolean).join(' · ');
            dialog.showModal();
          } else if (act === 'luz') {
            send(block, btn, btn.dataset.on === '1' ? 'luz-desligar' : 'luz-ligar');
          } else {
            send(block, btn, act);
          }
        });
      }
      blocks.set(id, block);
      return block;
    }

    // ---- câmeras: uma ou várias por impressora, em grade ou uma só (escolha guardada no navegador)
    // O navegador abre no máximo 6 conexões com o Vigia; cada vídeo ao vivo ocupa uma. Até MAX_STREAMS
    // câmeras na tela vão ao vivo, as outras viram uma foto a cada 2 s.
    const MAX_STREAMS = 4;
    let streamOrder = [];
    function loadView(id) {
      try { return localStorage.getItem('vigia.cams.' + id) || 'grid'; } catch (_) { return 'grid'; }
    }
    function saveView(id, view) {
      try { localStorage.setItem('vigia.cams.' + id, view); } catch (_) { /* navegador sem armazenamento */ }
    }

    function makeTile(block, cid) {
      const el = document.createElement('figure');
      el.className = 'cam-tile';
      const img = document.createElement('img');
      img.alt = tr('cam.alt');
      img.hidden = true;
      const msg = document.createElement('p');
      msg.className = 'cam-tile-msg';
      const caption = document.createElement('figcaption');
      el.append(img, msg, caption);
      const tile = { id: cid, el, img, msg, caption, mode: null, timer: null, visible: false, cam: null };
      img.addEventListener('error', () => {
        clearInterval(tile.timer); tile.timer = null; tile.mode = null; img.hidden = true;
      });
      const open = () => { if (el.getAttribute('role') === 'button') setView(block, cid); };
      el.addEventListener('click', open);
      el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
      block.tiles.set(cid, tile);
      return tile;
    }

    function setTileMode(block, tile, mode) {
      if (tile.mode === mode) return;
      clearInterval(tile.timer);
      tile.timer = null;
      const base = `/api/impressoras/${block.id}`;
      const q = 'camera=' + encodeURIComponent(tile.id);
      if (mode === 'stream') {
        tile.img.src = `${base}/ao-vivo?${q}&t=${Date.now()}`;
      } else if (mode === 'snap') {
        const load = () => { tile.img.src = `${base}/foto.jpg?${q}&largura=640&t=${Date.now()}`; };
        load();
        tile.timer = setInterval(load, 2000);
      } else {
        tile.img.removeAttribute('src');
      }
      tile.img.hidden = !mode;
      tile.mode = mode;
    }

    function assignStreams() {
      let budget = MAX_STREAMS;
      for (const id of streamOrder) {
        const block = blocks.get(id);
        if (!block) continue;
        for (const tile of block.tiles.values()) {
          setTileMode(block, tile, tile.visible ? (budget-- > 0 ? 'stream' : 'snap') : null);
        }
      }
    }

    function setView(block, view) {
      block.view = view;
      saveView(block.id, view);
      if (block.lastP) renderCameras(block, block.lastP);
      assignStreams();
    }

    function renderViews(block, cams, view) {
      const views = role(block, 'cam-views');
      views.hidden = cams.length < 2;
      if (cams.length < 2) return;
      const sig = cams.map((c) => c.id + ':' + c.name).join('|');
      if (block.viewsSig !== sig) {
        block.viewsSig = sig;
        const btn = (label, value) => {
          const b = document.createElement('button');
          b.type = 'button';
          b.dataset.view = value;
          b.textContent = label;
          b.title = label;
          b.addEventListener('click', () => setView(block, value));
          return b;
        };
        views.replaceChildren(btn(tr('cam.view_grid'), 'grid'), ...cams.map((c) => btn(c.name, c.id)));
      }
      for (const b of views.children) b.setAttribute('aria-pressed', String(b.dataset.view === view));
    }

    function renderCameras(block, p) {
      block.lastP = p;
      const cams = (p.cameras || []).filter((c) => c.enabled);
      const grid = role(block, 'cam-grid');
      const box = role(block, 'camera-box');
      const snap = role(block, 'camera-snap');
      const info = role(block, 'camera-info');
      const ids = new Set(cams.map((c) => c.id));
      for (const [cid, tile] of block.tiles) {
        if (!ids.has(cid)) { setTileMode(block, tile, null); tile.el.remove(); block.tiles.delete(cid); }
      }
      if (!cams.length) {
        grid.hidden = true;
        role(block, 'camera-empty').hidden = false;
        role(block, 'camera-msg').textContent = tr('cam.off');
        box.classList.remove('two');
        renderViews(block, cams, '');
        snap.hidden = true;
        info.textContent = '';
        return;
      }
      let view = cams.length === 1 ? cams[0].id : block.view;
      if (view !== 'grid' && !ids.has(view)) view = 'grid';
      const single = view !== 'grid';
      cams.forEach((c, i) => {
        const tile = block.tiles.get(c.id) || makeTile(block, c.id);
        if (grid.children[i] !== tile.el) grid.insertBefore(tile.el, grid.children[i] || null);
        tile.cam = c;
        tile.caption.textContent = c.name;
        tile.msg.textContent = c.ok ? '' : (c.error || tr('cam.waiting'));
        tile.el.hidden = single && c.id !== view;
        tile.visible = !tile.el.hidden && c.ok;
        if (single) {
          tile.el.removeAttribute('role'); tile.el.removeAttribute('tabindex'); tile.el.removeAttribute('aria-label');
        } else {
          tile.el.setAttribute('role', 'button'); tile.el.tabIndex = 0;
          tile.el.setAttribute('aria-label', tr('cam.only', { name: c.name }));
        }
      });
      grid.hidden = false;
      role(block, 'camera-empty').hidden = true;
      grid.className = 'cam-grid ' + (single ? 'single' : 'n' + cams.length);
      box.classList.toggle('two', !single && cams.length === 2);
      renderViews(block, cams, view);
      const shown = single ? cams.find((c) => c.id === view) : null;
      snap.hidden = !(shown && shown.ok);
      if (shown) snap.href = `/api/impressoras/${block.id}/foto.jpg?camera=${encodeURIComponent(shown.id)}`;
      info.textContent = shown && shown.ok && shown.resolution && cams.length === 1 ? shown.resolution.join(' × ') : '';
    }

    function renderPrinter(block, p) {
      const st = p.status;
      const state = printerState(p);
      block.current = { state, name: p.name, file: st ? st.file : '' };
      role(block, 'name').textContent = p.name;
      role(block, 'profile').textContent = p.profile_name || tr('panel.printer');
      role(block, 'profile').title = p.connection || '';
      const badge = role(block, 'badge');
      badge.dataset.state = state;
      badge.textContent = T['state.' + state] || state;
      role(block, 'file').textContent = st && st.file ? st.file : '';

      const showProgress = !!(st && st.active && st.progress != null);
      role(block, 'progress-wrap').hidden = !showProgress;
      if (showProgress) {
        role(block, 'progress-bar').style.width = Math.min(100, st.progress) + '%';
        role(block, 'progress-pct').textContent = `${st.progress}%`;
        role(block, 'layer').textContent = st.layer_total
          ? tr('panel.layer', { layer: st.layer, layers: st.layer_total }) : '';
        const elapsed = p.job_started_at ? Date.now() / 1000 - p.job_started_at : 0;
        role(block, 'elapsed').textContent = elapsed >= 60
          ? tr('panel.elapsed', { time: fmtDuration(elapsed) }) : '';
        role(block, 'eta').textContent = etaText(p.eta);
      }
      const tl = p.timelapse || {};
      const tlBadge = role(block, 'tl-badge');
      tlBadge.hidden = !(tl.recording || tl.rendering);
      tlBadge.textContent = tl.recording ? tr('tl.recording', { n: tl.frames }) : tr('tl.rendering');
      role(block, 'nozzle').textContent = st ? temp(st.nozzle, st.nozzle_target) : '—';
      role(block, 'bed').textContent = st ? temp(st.bed, st.bed_target) : '—';

      const err = role(block, 'error');
      err.hidden = !(p.error && !p.online);
      err.textContent = p.error || '';

      const btn = (act) => $(`[data-act="${act}"]`, block.el);
      btn('pausar').hidden = state !== 'printing';
      btn('retomar').hidden = state !== 'paused';
      btn('cancelar').hidden = !(state === 'printing' || state === 'paused');
      const light = btn('luz');
      light.hidden = !(p.capabilities.light && p.online && st);
      light.textContent = st && st.led ? tr('btn.light_off') : tr('btn.light_on');
      light.dataset.on = st && st.led ? '1' : '0';
      renderAdjust(block, p);
      renderCalib(block, p);
    }

    // ---- ajustes durante a impressão
    const ADJ_ORDER = ['nozzle', 'bed', 'speed', 'flow', 'fan', 'z'];

    function adjCurrent(st, kind) {
      const v = { nozzle: st.nozzle_target, bed: st.bed_target, speed: st.speed, flow: st.flow,
                  fan: st.fan, z: st.z_offset }[kind];
      if (v != null) return Number(v);
      return { speed: 100, flow: 100, fan: 0, z: 0 }[kind] ?? null;
    }

    function adjFormat(kind, v) {
      if (v == null) return '—';
      if (kind === 'nozzle' || kind === 'bed') return `${Math.round(v)} °C`;
      if (kind === 'z') return `${v >= 0 ? '+' : ''}${v.toFixed(2)} mm`;
      return `${Math.round(v)}%`;
    }

    function renderAdjust(block, p) {
      const box = role(block, 'adjust');
      const st = p.status;
      const kinds = ADJ_ORDER.filter((k) => p.adjust && p.adjust[k]);
      box.hidden = !(st && st.active && p.online && kinds.length);
      if (box.hidden) { block.adjPending = {}; return; }
      const list = role(block, 'adjust-list');
      const key = kinds.join(',');
      if (list.dataset.kinds !== key) {
        list.dataset.kinds = key;
        list.replaceChildren(...kinds.map((kind) => {
          const row = document.createElement('div');
          row.className = 'adjust-row';
          row.dataset.kind = kind;
          const label = document.createElement('span');
          label.className = 'label';
          label.textContent = T['adj.' + kind] || kind;
          const value = document.createElement('span');
          value.className = 'value';
          const mk = (sign) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'btn ghost';
            b.textContent = sign < 0 ? '−' : '+';
            b.setAttribute('aria-label', tr(sign < 0 ? 'adj.less' : 'adj.more', { setting: label.textContent }));
            b.addEventListener('click', () => adjustStep(block, kind, sign));
            return b;
          };
          row.append(label, mk(-1), value, mk(1));
          return row;
        }));
      }
      block.adjLimits = p.adjust;
      block.adjStatus = st;
      const now = Date.now();
      for (const row of list.children) {
        const kind = row.dataset.kind;
        const lim = p.adjust[kind];
        const pend = block.adjPending && block.adjPending[kind];
        const cur = adjCurrent(st, kind);
        if (pend && (now - pend.at > 8000 || (cur != null && Math.abs(cur - pend.value) < 1e-6))) {
          delete block.adjPending[kind];
        }
        const shown = block.adjPending && block.adjPending[kind] ? block.adjPending[kind].value : cur;
        const value = row.querySelector('.value');
        value.textContent = adjFormat(kind, shown);
        value.classList.toggle('pending', !!(block.adjPending && block.adjPending[kind]));
        const [less, more] = row.querySelectorAll('button');
        less.disabled = shown == null || shown <= lim.min + 1e-9;
        more.disabled = shown == null || shown >= lim.max - 1e-9;
      }
    }

    async function adjustStep(block, kind, sign) {
      const lim = block.adjLimits && block.adjLimits[kind];
      if (!lim) return;
      block.adjPending = block.adjPending || {};
      const base = block.adjPending[kind] ? block.adjPending[kind].value : adjCurrent(block.adjStatus, kind);
      if (base == null) return;
      let next = Math.min(lim.max, Math.max(lim.min, base + sign * lim.step));
      if (lim.levels && lim.levels.length) {   // Bambu: só os níveis da impressora
        const up = lim.levels.filter((v) => v > base + 1e-9);
        const down = lim.levels.filter((v) => v < base - 1e-9);
        next = sign > 0 ? (up.length ? up[0] : base) : (down.length ? down[down.length - 1] : base);
      }
      next = kind === 'z' ? Math.round(next * 1000) / 1000 : Math.round(next);
      if (Math.abs(next - base) < 1e-9) return;
      block.adjPending[kind] = { value: next, at: Date.now() };
      const row = $(`.adjust-row[data-kind="${kind}"]`, block.el);
      row.querySelector('.value').textContent = adjFormat(kind, next);
      row.querySelector('.value').classList.add('pending');
      // espera os cliques pararem e manda só o valor final (um evento por ajuste, não por clique)
      block.adjTimers = block.adjTimers || {};
      clearTimeout(block.adjTimers[kind]);
      block.adjTimers[kind] = setTimeout(() => sendAdjust(block, kind), 700);
    }

    function sendAdjust(block, kind) {
      const pend = block.adjPending && block.adjPending[kind];
      if (!pend) return;
      const value = pend.value;
      pend.at = Date.now();
      const msg = role(block, 'msg');
      // um pedido por vez, na ordem
      block.adjQueue = (block.adjQueue || Promise.resolve()).then(async () => {
        try {
          await api('POST', `/api/impressoras/${block.id}/ajustar`, { kind, value });
          setMsg(msg, '');
        } catch (e) {
          if (block.adjPending[kind] && block.adjPending[kind].value === value) delete block.adjPending[kind];
          setMsg(msg, tr('msg.error', { error: e.message }), 'err');
        }
        setTimeout(refresh, 700);
      });
    }

    // ---- calibração
    function meshColor(v, maxAbs) {
      const t = Math.min(1, Math.abs(v) / (maxAbs || 1));
      const light = 93 - 25 * t;
      return v < 0 ? `hsl(210 70% ${light}%)` : `hsl(32 90% ${light}%)`;
    }

    function meshStats(rows) {
      const vals = rows.flat().filter((v) => v != null);
      const min = Math.min(...vals), max = Math.max(...vals);
      return { min, max, range: max - min };
    }

    function renderMeshBox(block, p, editable) {
      const box = role(block, 'mesh-box');
      if (!p.mesh || !p.mesh.mesh) { box.hidden = true; return; }
      box.hidden = false;
      const key = JSON.stringify(p.mesh.mesh);
      const m = block.mesh || (block.mesh = {});
      if (m.key !== key) { m.key = key; m.base = p.mesh.mesh; m.edits = {}; m.sel = null; m.dirty = true; }
      const sKey = JSON.stringify(p.screws || null);
      if (m.sKey !== sKey) { m.sKey = sKey; block.screws = p.screws; m.dirty = true; }
      if (m.editable !== editable) { m.editable = editable; m.dirty = true; if (!editable) m.sel = null; }
      if (m.dirty) drawMesh(block);
    }

    function meshValue(m, i, j) {
      const k = `${i},${j}`;
      return k in m.edits ? m.edits[k] : m.base[j][i];
    }

    function drawMesh(block) {
      const m = block.mesh;
      m.dirty = false;
      const box = role(block, 'mesh-box');
      const rows = m.base.map((row, j) => row.map((_, i) => meshValue(m, i, j)));
      const st = meshStats(rows);
      const maxAbs = Math.max(Math.abs(st.min), Math.abs(st.max));
      const parts = [];
      const title = document.createElement('p');
      title.className = 'caption';
      title.textContent = tr('cal.mesh_title', { range: st.range.toFixed(2) });
      parts.push(title);
      const table = document.createElement('table');
      table.className = 'mesh';
      for (let r = rows.length - 1; r >= 0; r--) {   // linha 0 é a frente: fundo em cima
        const tr_ = document.createElement('tr');
        rows[r].forEach((v, i) => {
          const td = document.createElement('td');
          td.textContent = v == null ? '—' : (v >= 0 ? '+' : '') + v.toFixed(2);
          if (v != null) td.style.background = meshColor(v, maxAbs);
          if (`${i},${r}` in m.edits) td.classList.add('edited');
          if (m.sel && m.sel[0] === i && m.sel[1] === r) td.classList.add('sel');
          if (m.editable && v != null) {
            td.classList.add('pick');
            td.tabIndex = 0;
            td.setAttribute('role', 'button');
            const pick = () => { m.sel = [i, r]; drawMesh(block); };
            td.addEventListener('click', pick);
            td.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
          }
          tr_.append(td);
        });
        const side = document.createElement('td');
        side.className = 'side';
        side.textContent = r === rows.length - 1 ? tr('cal.mesh_back') : (r === 0 ? tr('cal.mesh_front') : '');
        tr_.append(side);
        table.append(tr_);
      }
      parts.push(table);
      if (st.range > 0.5) {
        const warn = document.createElement('p');
        warn.className = 'caption';
        warn.textContent = tr('cal.mesh_big');
        parts.push(warn);
      }
      if (m.editable) {
        const hint = document.createElement('p');
        hint.className = 'caption';
        hint.textContent = tr('cal.mesh_edit_hint');
        parts.push(hint);
      }
      if (m.editable && m.sel) {
        const [i, j] = m.sel;
        const measured = m.base[j][i];
        const ed = document.createElement('div');
        ed.className = 'mesh-editor';
        const where = document.createElement('span');
        where.className = 'where';
        where.textContent = `${tr('cal.point', { col: i + 1, row: j + 1 })} · ${tr('cal.measured', { v: (measured >= 0 ? '+' : '') + measured.toFixed(3) })}`;
        const val = document.createElement('span');
        val.className = 'value';
        const cur = meshValue(m, i, j);
        val.textContent = `${cur >= 0 ? '+' : ''}${cur.toFixed(3)} mm`;
        const mk = (sign) => {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'btn ghost';
          b.textContent = sign < 0 ? '−' : '+';
          b.setAttribute('aria-label', tr(sign < 0 ? 'adj.less' : 'adj.more', { setting: where.textContent }));
          const next = Math.round((cur + sign * 0.01) * 1000) / 1000;
          b.disabled = Math.abs(next - measured) > 0.3 + 1e-9;
          b.addEventListener('click', () => {
            const k = `${i},${j}`;
            if (Math.abs(next - measured) < 1e-9) delete m.edits[k]; else m.edits[k] = next;
            drawMesh(block);
          });
          return b;
        };
        ed.append(where, mk(-1), val, mk(1));
        parts.push(ed);
      }
      const n = Object.keys(m.edits).length;
      if (m.editable && n) {
        const act = document.createElement('div');
        act.className = 'mesh-actions';
        const info = document.createElement('p');
        info.className = 'caption';
        info.textContent = tr('cal.edited_n', { n });
        const discard = document.createElement('button');
        discard.type = 'button';
        discard.className = 'btn ghost small';
        discard.textContent = tr('cal.discard');
        discard.addEventListener('click', () => { m.edits = {}; m.sel = null; drawMesh(block); });
        const save = document.createElement('button');
        save.type = 'button';
        save.className = 'btn primary small';
        save.dataset.role = 'mesh-save';
        save.textContent = tr('cal.save_mesh');
        save.addEventListener('click', async () => {
          const ok = await askConfirm(tr('cal.confirm_mesh_title'), tr('cal.confirm_mesh', { n }));
          if (!ok) return;
          const points = Object.entries(m.edits).map(([k, z]) => {
            const [i, j] = k.split(',').map(Number);
            return { i, j, z };
          });
          calibPost(block, save, `/api/impressoras/${block.id}/calibrar`, { kind: 'mesh_edit', points });
        });
        act.append(info, discard, save);
        parts.push(act);
      }
      if (block.screws) parts.push(renderScrews(block.screws));
      box.replaceChildren(...parts);
    }

    function renderScrews(sc) {
      const wrap = document.createElement('div');
      wrap.className = 'screws';
      const h = document.createElement('h4');
      h.textContent = tr('cal.screws_title');
      wrap.append(h);
      if (!sc.needed) {
        const ok = document.createElement('p');
        ok.className = 'msg ok';
        ok.textContent = tr('cal.screws_fine');
        wrap.append(ok);
        return wrap;
      }
      const grid = document.createElement('div');
      grid.className = 'screw-grid';
      const byName = Object.fromEntries(sc.screws.map((s) => [s.name, s]));
      for (const name of ['back_left', 'back_right', 'front_left', 'front_right']) {   // vista de cima
        const s = byName[name];
        if (!s) continue;
        const card = document.createElement('div');
        card.className = 'screw ' + s.action;
        const where = document.createElement('span');
        where.className = 'where';
        where.textContent = tr('cal.screw.' + name);
        const what = document.createElement('span');
        what.className = 'what';
        const mm = Math.abs(s.delta).toFixed(2);
        what.textContent = s.action === 'ref' ? tr('cal.screw_ref') : s.action === 'ok' ? tr('cal.screw_ok')
          : tr(s.action === 'lower' ? 'cal.screw_lower' : 'cal.screw_raise', { mm });
        card.append(where, what);
        if (s.action === 'lower' || s.action === 'raise') {
          const turns = document.createElement('span');
          turns.className = 'turns';
          turns.textContent = tr('cal.screw_turns', { clock: s.clock, turns: s.turns.toFixed(2) });
          card.append(turns);
        }
        grid.append(card);
      }
      const hint = document.createElement('p');
      hint.className = 'caption';
      hint.textContent = tr('cal.screws_hint', { thread: sc.thread || '?', pitch: sc.pitch });
      wrap.append(grid, hint);
      return wrap;
    }

    function renderCalib(block, p) {
      const box = role(block, 'calib');
      const opts = p.calibrate || {};
      const cal = p.calibration;
      const st = p.status;
      const idle = !!(st && (st.state === 'ready' || st.state === 'completed'));
      const running = !!(cal && cal.running);
      box.hidden = !(p.online && Object.keys(opts).length && (idle || running || (st && st.state === 'busy')));
      if (box.hidden) return;
      for (const item of $$('.calib-item', box)) {
        const kind = item.dataset.kind;
        item.hidden = !opts[kind];
        const input = $('[data-temp]', item);
        if (input && opts[kind] && !input.dataset.init) {
          input.dataset.init = '1';
          input.value = opts[kind].default;
          input.min = opts[kind].min;
          input.max = opts[kind].max;
          input.step = 5;
        }
      }
      for (const b of $$('[data-cal], [data-role="calib-mesh"]', box)) b.disabled = running || !idle;
      const run = role(block, 'calib-run');
      run.hidden = !running;
      if (running) {
        let text = tr('cal.running', { what: T['cal.' + cal.kind] || cal.kind,
                                       time: fmtDuration(Date.now() / 1000 - cal.started) });
        if (cal.progress && cal.progress.cycles) {
          text += ' · ' + tr('cal.cycle', { n: cal.progress.cycle || 0, total: cal.progress.cycles });
        }
        role(block, 'calib-status').textContent = text;
        role(block, 'calib-stop').hidden = !cal.kind.startsWith('pid');
        box.open = true;
      }
      renderMeshBox(block, p, idle && !running && !!opts.leveling);
      const res = role(block, 'calib-result');
      const key = cal && !cal.running ? `${cal.started}-${cal.finished}` : '';
      if (key === res.dataset.key) return;
      res.dataset.key = key;
      res.hidden = !key;
      if (!key) { res.replaceChildren(); return; }
      const what = T['cal.' + cal.kind] || cal.kind;
      const head = document.createElement('p');
      head.className = 'msg ' + (cal.ok ? 'ok' : 'err');
      head.textContent = cal.ok ? (cal.kind === 'mesh' ? '' : tr('cal.done', { what }))
                                : tr('cal.failed', { what, error: cal.error });
      const parts = [head];
      if (cal.ok && cal.result && cal.result.kp != null) {
        const v = document.createElement('p');
        v.textContent = `${tr('cal.pid_values')}: Kp ${cal.result.kp.toFixed(2)} · Ki ${cal.result.ki.toFixed(2)} · Kd ${cal.result.kd.toFixed(2)}`;
        parts.push(v);
      }
      res.hidden = cal.ok && cal.kind === 'mesh';   // ler a malha não precisa de mensagem
      res.replaceChildren(...parts);
      if (cal.kind === 'mesh') box.open = true;
    }

    const calibDialog = $('#calib-dialog');
    function askCalib(kind, temp) {
      return askConfirm(T['cal.' + kind] || kind, kind === 'leveling' ? tr('cal.confirm_leveling')
        : tr('cal.confirm_pid', { heater: tr(kind === 'pid_bed' ? 'cal.heater_bed' : 'cal.heater_nozzle'), temp }));
    }

    function askConfirm(title, text) {
      $('#calib-dialog-title').textContent = title;
      $('#calib-dialog-text').textContent = text;
      return new Promise((resolve) => {
        calibDialog.returnValue = '';
        calibDialog.addEventListener('close', () => resolve(calibDialog.returnValue === 'yes'), { once: true });
        calibDialog.showModal();
      });
    }

    async function calibPost(block, btn, url, body) {
      const msg = role(block, 'msg');
      if (btn) btn.disabled = true;
      try {
        await api('POST', url, body);
        setMsg(msg, '');
        setTimeout(refresh, 600);
      } catch (e) {
        setMsg(msg, tr('msg.error', { error: e.message }), 'err');
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    function bindCalib(block) {
      const el = block.el;
      for (const btn of $$('[data-cal]', el)) {
        btn.addEventListener('click', async () => {
          const kind = btn.dataset.cal;
          const input = $(`[data-temp="${kind}"]`, el);
          const temp = input ? Number(input.value) : null;
          if (!(await askCalib(kind, temp))) return;
          calibPost(block, btn, `/api/impressoras/${block.id}/calibrar`, { kind, temp });
        });
      }
      const mesh = $('[data-role="calib-mesh"]', el);
      mesh.addEventListener('click', () => calibPost(block, mesh, `/api/impressoras/${block.id}/calibrar`, { kind: 'mesh' }));
      const stop = $('[data-role="calib-stop"]', el);
      stop.addEventListener('click', () => calibPost(block, stop, `/api/impressoras/${block.id}/calibrar/parar`));
    }

    function renderChips(printers) {
      chips.hidden = printers.length < 2;
      if (chips.hidden) return;
      chips.replaceChildren(...printers.map((p) => {
        const a = document.createElement('a');
        a.href = '#p-' + p.id;
        const name = document.createElement('span');
        name.textContent = p.name;
        const badge = document.createElement('span');
        const state = printerState(p);
        badge.className = 'badge small';
        badge.dataset.state = state;
        badge.textContent = (T['state.' + state] || state)
          + (p.status && p.status.active && p.status.progress != null ? ` · ${p.status.progress}%` : '');
        a.append(name, badge);
        return a;
      }));
    }

    function renderEvents(events) {
      const ul = $('#events');
      if (!events.length) return;
      ul.replaceChildren(...events.map((ev) => {
        const li = document.createElement('li');
        const time = document.createElement('time');
        time.dateTime = new Date(ev.ts * 1000).toISOString();
        time.textContent = fmtTime(ev.ts);
        const span = document.createElement(ev.kind === 'timelapse_ready' ? 'a' : 'span');
        span.textContent = eventText(ev);
        if (ev.kind === 'timelapse_ready') span.href = '/timelapses';
        li.append(time, span);
        return li;
      }));
    }

    async function refresh() {
      try {
        const s = await api('GET', '/api/estado');
        if (!s.setup_done) { location.href = '/configurar'; return; }
        const ids = new Set(s.printers.map((p) => p.id));
        for (const [id, block] of blocks) {
          if (!ids.has(id)) {
            for (const tile of block.tiles.values()) setTileMode(block, tile, null);
            block.el.remove(); blocks.delete(id);
          }
        }
        s.printers.forEach((p, i) => {
          const block = blocks.get(p.id) || createBlock(p.id);
          if (container.children[i] !== block.el) container.insertBefore(block.el, container.children[i] || null);
          renderCameras(block, p);
          renderPrinter(block, p);
        });
        streamOrder = s.printers.map((p) => p.id);
        assignStreams();
        $('#no-printers').hidden = s.printers.length > 0;
        renderChips(s.printers);
        renderEvents(s.events);
      } catch (e) {
        for (const block of blocks.values()) setMsg(role(block, 'msg'), tr('msg.error', { error: e.message }), 'err');
      }
    }

    async function send(block, btn, action) {
      const msg = role(block, 'msg');
      btn.disabled = true;
      setMsg(msg, tr('msg.working'));
      try {
        await api('POST', `/api/impressoras/${block.id}/${action}`);
        setMsg(msg, tr('panel.sent'), 'ok');
        setTimeout(refresh, 800);
      } catch (e) {
        setMsg(msg, tr('msg.error', { error: e.message }), 'err');
      } finally {
        btn.disabled = false;
      }
    }

    dialog.addEventListener('close', () => {
      if (dialog.returnValue === 'yes' && cancelTarget) {
        send(cancelTarget, $('[data-act="cancelar"]', cancelTarget.el), 'cancelar');
      }
      cancelTarget = null;
    });

    const loop = async () => {
      await refresh();
      setTimeout(loop, document.hidden ? 10000 : 2000);
    };
    loop();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  }

  // ---------------------------------------------------------------- configurações / assistente
  async function initConfig() {
    const sections = $('.sections');
    const wizard = sections.dataset.wizard === 'true';
    const forms = {
      geral: $('#geral'), impressora: $('#impressora'), camera: $('#camera'), telegram: $('#telegram'),
    };
    if ($('#timelapse')) forms.timelapse = $('#timelapse');  // só em Configurações (não no assistente)
    const editor = $('#editor');
    const val = (form, name) => form.elements[name];
    const msgOf = (form) => $('.msg', form);

    let [cfg, profiles] = await Promise.all([api('GET', '/api/config'), api('GET', '/api/perfis')]);
    let chatsSeen = cfg.telegram.chat_ids.length;
    let editingId = null;  // impressora no editor (null = nova)
    let editingCam = null; // câmera no formulário (null = nova)
    let lastState = null;

    const printerCfg = (id) => cfg.printers.find((p) => p.id === id) || null;
    const profileOf = (id) => profiles.find((p) => p.id === id) || profiles[0];
    const currentProfile = () => profileOf(val(forms.impressora, 'profile').value);

    // ---- impressora
    $('#pr-profile').replaceChildren(...profiles.map((p) => new Option(p.name, p.id)));

    async function loadSerialPorts(selected) {
      const sel = $('#pr-serial');
      let ports = [];
      try { ports = await api('GET', '/api/portas-seriais'); } catch (_) { /* sem portas */ }
      const usbIds = currentProfile().usb_ids || [];
      const suggested = ports.find((p) => p.usb_id && usbIds.includes(p.usb_id));
      const used = new Map(cfg.printers.filter((p) => p.id !== editingId && p.serial_port)
        .map((p) => [p.serial_port, p.name || profileOf(p.profile).name]));
      const opts = ports.map((p) => {
        let label = `${p.name} — ${p.path}`;
        if (used.has(p.path)) label += ` (${tr('cam.in_use', { name: used.get(p.path) })})`;
        else if (suggested && p.path === suggested.path) label += ` (${tr('pr.suggested')})`;
        return new Option(label, p.path);
      });
      if (!ports.length) {
        const none = new Option(tr('pr.serial_none'), '');
        none.disabled = true;
        opts.push(none);
      }
      opts.push(new Option(tr('pr.serial_other'), '__custom'));
      sel.replaceChildren(...opts);
      const known = ports.some((p) => p.path === selected);
      if (known) sel.value = selected;
      else if (selected) { sel.value = '__custom'; val(forms.impressora, 'serial_custom').value = selected; }
      else if (suggested && !used.has(suggested.path)) sel.value = suggested.path;
      else sel.value = ports.length ? ports[0].path : '__custom';
      $('#pr-serial-custom').hidden = sel.value !== '__custom';
    }

    function updateDriverUI(applyDefaults, serial) {
      const f = forms.impressora;
      const prof = currentProfile();
      for (const fs of $$('[data-driver]', f)) fs.hidden = !fs.dataset.driver.split(' ').includes(prof.driver);
      $('#pr-profile-hint').textContent = prof.hint || '';
      $('#pr-lan').hidden = !(prof.driver === 'flashforge' && prof.lan_api);
      const lanBox = val(f, 'lan_mode');
      if (prof.lan_required) lanBox.checked = true;           // Creator 5: só tem a API
      else if (lanBox.disabled) lanBox.checked = false;       // saiu de um modelo que exigia
      lanBox.disabled = !!prof.lan_required;
      updateLanUI();
      const klipper = prof.driver === 'moonraker';
      const bambu = prof.driver === 'bambu';
      $('#pr-moonraker').hidden = !klipper;
      $('#pr-bambu').hidden = !bambu;
      $('#pr-port').hidden = bambu;
      const savedBambu = editingId && printerCfg(editingId);
      const hasCode = !!(savedBambu && savedBambu.driver === 'bambu' && savedBambu.access_code_set);
      val(f, 'access_code').placeholder = hasCode ? tr('pr.bambu_code_saved') : '';
      $('#pr-bambu-code-hint').textContent = hasCode ? tr('pr.bambu_code_keep') : tr('pr.bambu_code_hint');
      $('#pr-host-label').textContent = tr(klipper ? 'pr.host_klipper' : 'pr.host');
      const host = val(f, 'host');
      host.inputMode = klipper ? 'url' : 'decimal';
      host.placeholder = klipper ? 'mainsailos.local' : '192.168.1.31';
      const saved = editingId && printerCfg(editingId);
      const hasKey = !!(saved && saved.driver === 'moonraker' && saved.api_key_set);
      val(f, 'api_key').placeholder = hasKey ? tr('pr.api_key_saved') : '';
      $('#pr-api-key-hint').textContent = hasKey ? tr('pr.api_key_keep') : tr('pr.api_key_hint');
      val(f, 'name').placeholder = prof.name;
      if (applyDefaults) {
        if (prof.defaults.port) val(f, 'port').value = prof.defaults.port;
        if (prof.defaults.baudrate) val(f, 'baudrate').value = String(prof.defaults.baudrate);
      }
      if (prof.driver === 'marlin') loadSerialPorts(serial !== undefined ? serial : selectedSerial());
      $('#printer-test').hidden = true;
    }

    function updateLanUI() {
      const f = forms.impressora;
      const on = !$('#pr-lan').hidden && val(f, 'lan_mode').checked;
      $('#pr-lan-code').hidden = !on;
      const saved = editingId && printerCfg(editingId);
      const hasCode = !!(saved && saved.lan_mode && saved.check_code_set);
      val(f, 'check_code').placeholder = hasCode ? tr('pr.lan_code_saved') : '';
      $('#pr-lan-code-hint').textContent = hasCode ? tr('pr.lan_code_keep') : tr('pr.lan_code_hint');
    }

    function selectedSerial() {
      const sel = $('#pr-serial').value;
      return sel === '__custom' ? val(forms.impressora, 'serial_custom').value.trim() : sel;
    }

    function fillPrinter(p) {
      const f = forms.impressora;
      const prof = profileOf(p ? p.profile : (profiles[0] && profiles[0].id));
      val(f, 'profile').value = prof.id;
      val(f, 'name').value = p ? p.name : '';
      val(f, 'host').value = p ? p.host : '';
      // Modelo só com a API (Creator 5): o campo Porta é o da API (8898).
      val(f, 'port').value = p ? (prof.lan_required ? p.http_port : p.port) : (prof.defaults.port || 8899);
      val(f, 'baudrate').value = String(p ? p.baudrate : (prof.defaults.baudrate || 115200));
      val(f, 'poll_seconds').value = p ? p.poll_seconds : 5;
      val(f, 'lan_mode').checked = !!(p && p.lan_mode);
      val(f, 'check_code').value = '';
      val(f, 'api_key').value = '';
      val(f, 'access_code').value = '';
      val(f, 'serial_number').value = p && p.driver === 'bambu' ? (p.serial_number || '') : '';
      f.dataset.mqttPort = p && p.mqtt_port ? p.mqtt_port : 8883;
      f.dataset.cameraPort = p && p.camera_port ? p.camera_port : 6000;
      f.dataset.httpPort = p && p.http_port ? p.http_port : 8898;
      val(f, 'serial_custom').value = '';
      $('#pr-serial').replaceChildren();
      updateDriverUI(false, p ? p.serial_port : '');
      setMsg(msgOf(f), '');
      const rm = $('#pr-remove');
      if (rm) rm.hidden = !p;
      const title = $('[data-role="printer-title"]', f);
      if (!wizard) title.textContent = p ? tr('pr.edit_title', { name: displayName(p) }) : tr('pr.new_title');
    }

    function displayName(p) {
      const live = lastState && lastState.printers.find((x) => x.id === p.id);
      return p.name || (live && live.name) || profileOf(p.profile).name;
    }

    function printerBody() {
      const f = forms.impressora;
      const apiOnly = !!currentProfile().lan_required;
      const port = Number(val(f, 'port').value);
      return {
        profile: val(f, 'profile').value,
        name: val(f, 'name').value.trim(),
        host: val(f, 'host').value.trim(),
        port: (!apiOnly && port) || 8899,
        serial_port: selectedSerial(),
        baudrate: Number(val(f, 'baudrate').value) || 115200,
        poll_seconds: Number(val(f, 'poll_seconds').value) || 5,
        lan_mode: !$('#pr-lan').hidden && val(f, 'lan_mode').checked,
        check_code: val(f, 'check_code').value.trim() || null,
        http_port: (apiOnly ? port : Number(f.dataset.httpPort)) || 8898,
        api_key: currentProfile().driver === 'moonraker' ? (val(f, 'api_key').value.trim() || null) : null,
        serial_number: currentProfile().driver === 'bambu' ? val(f, 'serial_number').value.trim().toUpperCase() : '',
        access_code: currentProfile().driver === 'bambu' ? (val(f, 'access_code').value.trim() || null) : null,
        mqtt_port: Number(f.dataset.mqttPort) || 8883,
        camera_port: Number(f.dataset.cameraPort) || 6000,
      };
    }

    function printerMissing() {
      const b = printerBody();
      if (currentProfile().driver === 'marlin') return b.serial_port ? '' : tr('wiz.need_serial');
      if (!b.host) return tr('wiz.need_host');
      const saved = editingId && printerCfg(editingId);
      if (currentProfile().driver === 'bambu') {
        const hasCode = !!(saved && saved.driver === 'bambu' && saved.access_code_set);
        return b.serial_number && (b.access_code || hasCode) ? '' : tr('pr.bambu_need');
      }
      if (b.lan_mode && !b.check_code && !(saved && saved.lan_mode && saved.check_code_set)) return tr('pr.lan_need_code');
      return '';
    }

    async function savePrinter() {
      const body = printerBody();
      const before = editingId && printerCfg(editingId);
      const refreshCameras = !before || before.profile !== body.profile;   // muda a lista (câmera da Bambu)
      if (editingId) {
        cfg = await api('PUT', `/api/impressoras/${editingId}`, body);
      } else {
        const r = await api('POST', '/api/impressoras', body);
        cfg = r.config;
        editingId = r.id;
        const rm = $('#pr-remove');
        if (rm) rm.hidden = false;
      }
      cameraEnabledForEditing();
      renderPrinterList();
      if (refreshCameras) await selectCamera(editingCam);
    }

    async function testPrinter() {
      const box = $('#printer-test');
      const body = printerBody();
      box.hidden = false;
      box.className = 'test-result';
      box.textContent = tr('pr.testing');
      try {
        const r = await api('POST', '/api/impressoras/testar', { ...body, id: editingId });
        const state = T['state.' + r.status.state] || r.status.state;
        box.textContent = (r.info.name || r.info.firmware)
          ? tr('pr.found', { name: r.info.name || r.info.machine_type, firmware: r.info.firmware, state })
          : tr('pr.found_busy', { state });
        return true;
      } catch (e) {
        box.className = 'test-result err';
        box.textContent = tr('msg.error', { error: e.message });
        if (currentProfile().driver === 'flashforge' && !currentProfile().lan_required && body.port !== 8899) {
          box.textContent += ' ' + tr('pr.port_hint', { port: body.port });
        }
        return false;
      }
    }

    $('#pr-profile').addEventListener('change', () => updateDriverUI(true));
    val(forms.impressora, 'lan_mode').addEventListener('change', () => {
      updateLanUI();
      if (val(forms.impressora, 'lan_mode').checked) val(forms.impressora, 'check_code').focus();
    });
    $('#pr-serial').addEventListener('change', (e) => { $('#pr-serial-custom').hidden = e.target.value !== '__custom'; });

    // ---- câmera
    const MAX_CAMERAS = 4;
    const camsOf = (id) => (id && printerCfg(id) ? printerCfg(id).cameras : []);
    function camName(p, c) {
      return (c.name || '').trim() || tr('cam.default_name', { n: p.cameras.indexOf(c) + 1 });
    }

    async function selectCamera(cid) {
      const cams = camsOf(editingId);
      const c = cams.find((x) => x.id === cid) || null;
      editingCam = c ? c.id : null;
      previewOff();
      await fillCamera(c, cams.length > 0);
    }

    function renderCamTabs() {
      const box = $('#cam-tabs');
      const p = editingId && printerCfg(editingId);
      const cams = p ? p.cameras : [];
      if (box) {
        const tabs = cams.map((c, i) => {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'btn ghost small';
          b.setAttribute('role', 'tab');
          b.setAttribute('aria-selected', String(c.id === editingCam));
          b.textContent = camName(p, c);
          if (i === 0 && cams.length > 1) {
            const tag = document.createElement('span');
            tag.className = 'main-tag';
            tag.textContent = ' · ' + tr('cam.main_tag');
            b.append(tag);
          }
          b.addEventListener('click', () => selectCamera(c.id));
          return b;
        });
        if (cams.length < MAX_CAMERAS) {
          const add = document.createElement('button');
          add.type = 'button';
          add.className = 'btn ghost small';
          add.setAttribute('role', 'tab');
          add.setAttribute('aria-selected', String(editingCam === null));
          add.textContent = editingCam === null ? tr('cam.new') : tr('cam.add');
          add.addEventListener('click', () => selectCamera(null));
          tabs.push(add);
        }
        box.replaceChildren(...tabs);
        box.hidden = !cams.length;   // sem câmeras: o formulário já é o da primeira
        $('#cam-main-hint').hidden = cams.length < 2;
        $('#cam-make-main').hidden = !editingCam || cams[0].id === editingCam;
        $('#cam-remove').hidden = !editingCam;
      }
    }

    async function fillCamera(c, adding = false) {
      const f = forms.camera;
      c = c || { enabled: adding, name: '', source: '', width: 1280, height: 720, fps: 15, rotate: 0, flip_h: false, flip_v: false };
      if (val(f, 'name')) val(f, 'name').value = c.name || '';
      val(f, 'enabled').checked = c.enabled;
      val(f, 'resolution').value = `${c.width}x${c.height}`;
      if (!val(f, 'resolution').value) val(f, 'resolution').value = '1280x720';
      val(f, 'fps').value = c.fps;
      val(f, 'rotate').value = String(c.rotate);
      val(f, 'flip_h').checked = c.flip_h;
      val(f, 'flip_v').checked = c.flip_v;
      val(f, 'source').value = '';
      let devices = [];
      try { devices = await api('GET', '/api/camera/dispositivos'); } catch (_) { /* sem webcams */ }
      const editing = editingId && printerCfg(editingId);
      if (editing && profileOf(editing.profile).capabilities.camera) {
        devices.unshift({ source: 'bambu', name: tr('cam.bambu'), builtin: true });
      }
      const used = new Map();   // webcam -> quem já usa (outra impressora ou outra câmera desta)
      for (const p of cfg.printers) {
        for (const cam of p.cameras) {
          if (cam.id === editingCam || !cam.enabled || !cam.source) continue;
          if (cam.source === 'bambu' && p.id !== editingId) continue;   // cada Bambu tem a sua
          used.set(cam.source, p.id === editingId ? camName(p, cam) : displayName(p));
        }
      }
      const sel = $('#cam-device');
      const opts = devices.map((d) => {
        const inUse = used.has(d.source) ? ` — ${tr('cam.in_use', { name: used.get(d.source) })}` : '';
        return new Option(d.builtin ? `${d.name}${inUse}` : `${d.name} (${d.source})${inUse}`, d.source);
      });
      if (!devices.some((d) => !d.builtin)) {
        const none = new Option(tr('cam.none_found'), '');
        none.disabled = true;
        opts.push(none);
      }
      opts.push(new Option(tr('cam.custom'), '__custom'));
      sel.replaceChildren(...opts);
      const free = devices.find((d) => !used.has(d.source));
      if (devices.some((d) => d.source === c.source)) sel.value = c.source;
      else if (c.source) { sel.value = '__custom'; val(f, 'source').value = c.source; }
      else sel.value = free ? free.source : '__custom';
      $('#cam-custom').hidden = sel.value !== '__custom';
      setMsg(msgOf(f), '');
      cameraEnabledForEditing();
    }

    function cameraEnabledForEditing() {
      const f = forms.camera;
      const ok = !!editingId;
      $('#cam-need-printer').hidden = ok;
      for (const el of f.elements) if (el.type !== 'fieldset') el.disabled = !ok;
      const title = $('[data-role="camera-title"]', f);
      const p = editingId && printerCfg(editingId);
      if (!wizard) title.textContent = p ? tr('cam.title_of', { name: displayName(p) }) : tr('sec.camera');
      renderCamTabs();
    }

    function cameraBody() {
      const f = forms.camera;
      const sel = $('#cam-device').value;
      const [width, height] = val(f, 'resolution').value.split('x').map(Number);
      return {
        name: val(f, 'name') ? val(f, 'name').value.trim() : '',
        enabled: val(f, 'enabled').checked,
        source: sel === '__custom' ? val(f, 'source').value.trim() : sel,
        width, height,
        fps: Number(val(f, 'fps').value) || 15,
        rotate: Number(val(f, 'rotate').value) || 0,
        flip_h: val(f, 'flip_h').checked,
        flip_v: val(f, 'flip_v').checked,
      };
    }

    async function saveCamera() {
      if (!editingId) throw new Error(tr('cam.need_printer'));
      const body = cameraBody();
      if (editingCam) {
        cfg = await api('PUT', `/api/impressoras/${editingId}/cameras/${editingCam}`, body);
      } else {
        if (wizard && !body.enabled) return;   // assistente: câmera desmarcada, nada a criar
        const r = await api('POST', `/api/impressoras/${editingId}/cameras`, body);
        cfg = r.config;
        editingCam = r.id;
      }
      renderCamTabs();
      fillTimelapseCamera();
    }

    $('#cam-device').addEventListener('change', (e) => { $('#cam-custom').hidden = e.target.value !== '__custom'; });

    // ---- timelapse
    const MARK_LINE = 'M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]';
    function fillTimelapse(p) {
      const f = forms.timelapse;
      if (!f) return;
      const t = (p && p.timelapse) || { enabled: false, interval_seconds: 30, fps: 30, telegram: true };
      val(f, 'enabled').checked = t.enabled;
      val(f, 'interval_seconds').value = t.interval_seconds;
      val(f, 'fps').value = String(t.fps);
      val(f, 'telegram').checked = t.telegram;
      fillTimelapseCamera(t.camera || '');
      for (const el of f.elements) if (el.type !== 'fieldset') el.disabled = !p;
      $('[data-role="tl-title"]', f).textContent = p ? tr('tl.title_of', { name: displayName(p) }) : tr('sec.timelapse');
      setMsg(msgOf(f), p ? '' : tr('tl.need_printer'));
      renderMarks();
    }

    function fillTimelapseCamera(selected) {
      const f = forms.timelapse;
      if (!f) return;
      const p = editingId && printerCfg(editingId);
      const cams = p ? p.cameras : [];
      const sel = val(f, 'camera');
      const current = selected !== undefined ? selected : sel.value;
      sel.replaceChildren(new Option(tr('tl.camera_main', { name: cams[0] ? camName(p, cams[0]) : '' }), ''),
        ...cams.map((c) => new Option(camName(p, c), c.id)));
      sel.value = cams.some((c) => c.id === current) ? current : '';
      $('#tl-camera').hidden = cams.length < 2;
    }

    function renderMarks() {
      if (!forms.timelapse) return;
      const p = editingId && printerCfg(editingId);
      const live = p && lastState && lastState.printers.find((x) => x.id === editingId);
      const tl = live && live.timelapse;
      const needs = tl ? tl.needs_marks : !!(p && p.driver === 'marlin' && !profileOf(p.profile).capabilities.layers);
      $('#tl-marks').hidden = !needs;
      $('#tl-line').textContent = (tl && tl.mark_line) || MARK_LINE;
      const status = $('#tl-marks-status');
      status.textContent = tl && tl.marks_at ? tr('tl.marks_ok', { when: fmtTime(tl.marks_at) }) : tr('tl.marks_none');
      status.classList.toggle('ok', !!(tl && tl.marks_at));
    }

    async function saveTimelapse() {
      if (!editingId) throw new Error(tr('tl.need_printer'));
      const f = forms.timelapse;
      cfg = await api('PUT', `/api/impressoras/${editingId}/timelapse`, {
        enabled: val(f, 'enabled').checked,
        interval_seconds: Math.min(600, Math.max(5, Number(val(f, 'interval_seconds').value) || 30)),
        fps: Number(val(f, 'fps').value) || 30,
        telegram: val(f, 'telegram').checked,
        camera: val(f, 'camera').value,
      });
      fillTimelapse(printerCfg(editingId));
    }

    async function copyText(text, btn) {
      try {
        await navigator.clipboard.writeText(text);   // só em https ou localhost
      } catch (_) {
        const area = document.createElement('textarea');
        area.value = text;
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.append(area);
        area.select();
        document.execCommand('copy');
        area.remove();
      }
      const old = btn.textContent;
      btn.textContent = tr('tl.copied');
      setTimeout(() => { btn.textContent = old; }, 1500);
    }

    // ---- lista de impressoras (Configurações)
    function renderPrinterList() {
      const ul = $('#printer-list');
      if (!ul) return;
      if (!cfg.printers.length) {
        const li = document.createElement('li');
        li.className = 'muted';
        li.textContent = tr('pr.empty_list');
        ul.replaceChildren(li);
        return;
      }
      ul.replaceChildren(...cfg.printers.map((p) => {
        const live = lastState && lastState.printers.find((x) => x.id === p.id);
        const li = document.createElement('li');
        const info = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = displayName(p);
        const sub = document.createElement('span');
        sub.className = 'caption';
        const where = p.driver === 'marlin' ? p.serial_port : (p.driver === 'bambu' ? p.host : `${p.host}:${p.port}`);
        sub.textContent = [profileOf(p.profile).name, where]
          .filter(Boolean).join(' · ');
        info.append(name, sub);
        const badge = document.createElement('span');
        badge.className = 'badge';
        const state = live ? printerState(live) : 'unknown';
        badge.dataset.state = state;
        badge.textContent = T['state.' + state] || state;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn ghost small';
        btn.textContent = tr('pr.edit');
        btn.addEventListener('click', () => openEditor(p.id));
        li.append(info, badge, btn);
        if (p.id === editingId) li.setAttribute('aria-current', 'true');
        return li;
      }));
    }

    async function openEditor(id) {
      editingId = id;
      fillPrinter(id ? printerCfg(id) : null);
      await selectCamera(camsOf(id).length ? camsOf(id)[0].id : null);
      fillTimelapse(id ? printerCfg(id) : null);
      previewOff();
      editor.hidden = false;
      history.replaceState(null, '', id ? `#editar-${id}` : '#nova');
      renderPrinterList();
      editor.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function closeEditor() {
      editor.hidden = true;
      editingId = null;
      previewOff();
      history.replaceState(null, '', '#impressoras');
      renderPrinterList();
    }

    // ---- telegram
    function fillTelegram() {
      const f = forms.telegram;
      const tg = cfg.telegram;
      val(f, 'token').value = '';
      $('#tg-token-hint').textContent = tg.token_set
        ? tr('tg.token_saved', { hint: tg.token_hint }) + (tg.bot_username ? ' · ' + tr('tg.bot', { bot: tg.bot_username }) : '')
        : '';
      val(f, 'enabled').checked = tg.token_set ? tg.enabled : true;
      for (const k of ['notify_start', 'notify_pause', 'notify_finish', 'notify_offline', 'send_photo']) {
        val(f, k).checked = tg[k];
      }
      const paired = $('#tg-pairing');
      paired.hidden = !(tg.token_set && tg.bot_username);
      $('#tg-remove').hidden = !tg.token_set;
      if (!paired.hidden) {
        $('#tg-link').href = `https://t.me/${encodeURIComponent(tg.bot_username)}?start=${tg.pairing_code}`;
        $('#tg-code').textContent = tg.pairing_code;
        const ul = $('#tg-chats');
        if (!tg.chat_ids.length) {
          const li = document.createElement('li');
          li.className = 'muted';
          li.textContent = tr('tg.no_chats');
          ul.replaceChildren(li);
        } else {
          ul.replaceChildren(...tg.chat_ids.map((id) => {
            const li = document.createElement('li');
            const code = document.createElement('code');
            code.textContent = id;
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'btn ghost small';
            btn.textContent = tr('tg.unpair');
            btn.addEventListener('click', async () => {
              cfg = await api('DELETE', '/api/telegram/chats/' + id);
              chatsSeen = cfg.telegram.chat_ids.length;
              fillTelegram();
            });
            li.append(code, btn);
            return li;
          }));
        }
      }
    }

    async function saveTelegram() {
      const f = forms.telegram;
      const body = { enabled: val(f, 'enabled').checked };
      for (const k of ['notify_start', 'notify_pause', 'notify_finish', 'notify_offline', 'send_photo']) {
        body[k] = val(f, k).checked;
      }
      body.token = val(f, 'token').value.trim() || null;
      cfg = await api('PUT', '/api/config/telegram', body);
      chatsSeen = cfg.telegram.chat_ids.length;
      fillTelegram();
    }

    async function saveGeral() {
      const language = val(forms.geral, 'language').value;
      const changed = language !== cfg.language;
      cfg = await api('PUT', '/api/config/geral', { language });
      return changed;
    }

    const savers = { geral: saveGeral, impressora: savePrinter, camera: saveCamera, telegram: saveTelegram,
                     timelapse: saveTimelapse };

    // ---- prévia da câmera e atualização ao vivo
    const preview = $('#cam-preview');
    const previewEmpty = $('#cam-preview-empty');
    let previewOn = null;  // "impressora:câmera" que está na prévia
    function previewOff() {
      preview.removeAttribute('src');
      previewOn = null;
      preview.hidden = true;
      previewEmpty.hidden = false;
      $('p', previewEmpty).textContent = tr('cam.preview_hint');
    }
    preview.addEventListener('error', previewOff);

    async function pollState() {
      try {
        const s = await api('GET', '/api/estado');
        lastState = s;
        const live = editingId && s.printers.find((p) => p.id === editingId);
        const cam = live && editingCam ? (live.cameras || []).find((c) => c.id === editingCam) : null;
        const key = `${editingId}:${editingCam}`;
        if (cam && cam.ok && previewOn !== key) {
          preview.src = `/api/impressoras/${editingId}/ao-vivo?camera=${encodeURIComponent(editingCam)}&t=${Date.now()}`;
          previewOn = key;
        } else if ((!cam || !cam.ok) && previewOn) {
          previewOff();
        }
        preview.hidden = !(cam && cam.ok);
        previewEmpty.hidden = !!(cam && cam.ok);
        if (cam && !cam.ok && cam.enabled && cam.error) $('p', previewEmpty).textContent = cam.error;
        const camMsg = msgOf(forms.camera);
        if (cam && cam.ok && camMsg.textContent === tr('cam.waiting')) setMsg(camMsg, '');
        if (s.telegram.chats !== chatsSeen) {
          cfg = await api('GET', '/api/config');
          chatsSeen = cfg.telegram.chat_ids.length;
          fillTelegram();
        }
        renderPrinterList();
        if (!editor || !editor.hidden) renderMarks();
      } catch (_) { /* tenta de novo */ }
      setTimeout(pollState, 2500);
    }

    // ---- botões
    sections.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const form = btn.closest('form');
      btn.disabled = true;
      try {
        switch (btn.dataset.action) {
          case 'test-printer':
            await testPrinter();
            break;
          case 'refresh-serial':
            await loadSerialPorts(selectedSerial());
            break;
          case 'close-editor':
            closeEditor();
            break;
          case 'remove-printer': {
            const p = printerCfg(editingId);
            $('#confirm-yes').textContent = tr('pr.remove');
            const ok = await confirmDialog($('#confirm-dialog'), tr('pr.remove_confirm', { name: displayName(p) }));
            if (ok) {
              cfg = await api('DELETE', `/api/impressoras/${editingId}`);
              closeEditor();
            }
            break;
          }
          case 'main-camera':
            cfg = await api('POST', `/api/impressoras/${editingId}/cameras/${editingCam}/principal`);
            renderCamTabs();
            fillTimelapseCamera();
            setMsg(msgOf(form), tr('msg.saved'), 'ok');
            break;
          case 'remove-camera': {
            const p = printerCfg(editingId);
            const c = p.cameras.find((x) => x.id === editingCam);
            $('#confirm-yes').textContent = tr('cam.remove');
            if (await confirmDialog($('#confirm-dialog'), tr('cam.remove_confirm', { name: camName(p, c) }))) {
              cfg = await api('DELETE', `/api/impressoras/${editingId}/cameras/${editingCam}`);
              const rest = camsOf(editingId);
              await selectCamera(rest.length ? rest[0].id : null);
              fillTimelapseCamera();
            }
            break;
          }
          case 'apply-camera':
            val(forms.camera, 'enabled').checked = true;
            await saveCamera();
            setMsg(msgOf(form), tr('cam.waiting'));
            break;
          case 'tl-copy':
            await copyText($('#tl-line').textContent, btn);
            break;
          case 'tg-new-code':
            cfg = await api('POST', '/api/telegram/novo-codigo');
            fillTelegram();
            break;
          case 'tg-test': {
            const r = await api('POST', '/api/telegram/teste');
            setMsg(msgOf(form), tr('tg.sent', { n: r.sent }), 'ok');
            break;
          }
          case 'tg-remove':
            cfg = await api('PUT', '/api/config/telegram', { enabled: false, token: '' });
            fillTelegram();
            setMsg(msgOf(form), tr('msg.saved'), 'ok');
            break;
          default:
        }
      } catch (err) {
        if (form) setMsg(msgOf(form), tr('msg.error', { error: err.message }), 'err');
      } finally {
        btn.disabled = false;
      }
    });

    for (const [name, form] of Object.entries(forms)) {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const btn = $('button[type=submit]', form);
        if (btn) btn.disabled = true;
        try {
          if (name === 'impressora' && printerMissing()) throw new Error(printerMissing());
          const changedLang = await savers[name]();
          setMsg(msgOf(form), tr('msg.saved'), 'ok');
          if (name === 'impressora' && !wizard) {
            fillPrinter(printerCfg(editingId));
            setMsg(msgOf(form), tr('msg.saved'), 'ok');
          }
          if (name === 'geral' && changedLang) location.reload();
        } catch (err) {
          setMsg(msgOf(form), tr('msg.error', { error: err.message }), 'err');
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    fillTelegram();
    if (wizard) {
      editingId = cfg.printers.length ? cfg.printers[0].id : null;
      fillPrinter(printerCfg(editingId));
      await selectCamera(camsOf(editingId).length ? camsOf(editingId)[0].id : null);
      initWizard(forms, savers, testPrinter, printerMissing, () => editingId);
    } else {
      $('#pr-add').addEventListener('click', () => openEditor(null));
      renderPrinterList();
      const hash = location.hash.slice(1);
      const editMatch = hash.match(/^editar-(\w+)$/);
      if (editMatch && printerCfg(editMatch[1])) await openEditor(editMatch[1]);
      else if (hash === 'nova') await openEditor(null);
      else if (hash === 'camera' && cfg.printers.length) await openEditor(cfg.printers[0].id);
      else if (hash) {
        const target = document.getElementById(hash);
        if (target) target.scrollIntoView();
      }
    }
    pollState();
  }

  function initWizard(forms, savers, testPrinter, printerMissing, currentId) {
    const order = ['geral', 'impressora', 'camera', 'telegram'];
    const steps = $$('#steps li');
    const back = $('#wiz-back');
    const skip = $('#wiz-skip');
    const next = $('#wiz-next');
    let idx = Math.min(order.length - 1, Math.max(0, parseInt((location.hash.match(/passo-(\d)/) || [])[1] || '0', 10)));

    function show() {
      order.forEach((name, i) => forms[name].classList.toggle('current', i === idx));
      steps.forEach((li, i) => {
        li.toggleAttribute('aria-current', i === idx);
        if (i === idx) li.setAttribute('aria-current', 'step');
        li.classList.toggle('done', i < idx);
      });
      back.hidden = idx === 0;
      skip.hidden = idx === 0;
      next.textContent = idx === order.length - 1 ? tr('wiz.finish') : tr('wiz.next');
      history.replaceState(null, '', '#passo-' + idx);
      window.scrollTo({ top: 0 });
    }

    async function finish() {
      await api('POST', '/api/configuracao/concluir');
      location.href = '/';
    }

    async function advance(save) {
      const name = order[idx];
      const form = forms[name];
      next.disabled = true;
      try {
        if (save) {
          if (name === 'impressora') {
            const missing = printerMissing();
            if (missing) { setMsg($('.msg', form), missing, 'err'); return; }
            await savers.impressora();
            if (!(await testPrinter())) return;
          } else if (name === 'camera') {
            if (currentId()) await savers.camera();
          } else if (name === 'telegram') {
            await savers.telegram();
          } else {
            const changedLang = await savers[name]();
            if (name === 'geral' && changedLang) { location.hash = 'passo-1'; location.reload(); return; }
          }
        }
        if (idx === order.length - 1) { await finish(); return; }
        idx += 1;
        show();
      } catch (err) {
        setMsg($('.msg', form), tr('msg.error', { error: err.message }), 'err');
      } finally {
        next.disabled = false;
      }
    }

    back.addEventListener('click', () => { if (idx > 0) { idx -= 1; show(); } });
    skip.addEventListener('click', () => advance(false));
    next.addEventListener('click', () => advance(true));
    show();
  }

  // ---------------------------------------------------------------- timelapses
  async function initTimelapses() {
    const list = $('#tl-list');
    const tpl = $('#tl-item');
    const filter = $('#tl-filter');
    let current = new URLSearchParams(location.search).get('impressora') || '';
    let items = [];
    const fmtSize = (b) => {
      const n = (v) => v.toLocaleString(LANG, { maximumFractionDigits: 1 });
      if (b >= 1e9) return `${n(b / 1e9)} GB`;
      return b >= 1e6 ? `${n(b / 1e6)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;
    };

    function chip(label, id) {
      const a = document.createElement('a');
      a.href = id ? `?impressora=${encodeURIComponent(id)}` : '/timelapses';
      a.textContent = label;
      if (id === current) a.setAttribute('aria-current', 'true');
      a.addEventListener('click', (e) => {
        e.preventDefault();
        current = id;
        history.replaceState(null, '', a.href);
        render();
      });
      return a;
    }

    function card(it) {
      const li = tpl.content.firstElementChild.cloneNode(true);
      const r = (name) => $(`[data-role="${name}"]`, li);
      r('poster').src = it.poster_url;
      r('printer').textContent = it.printer || '';
      r('file').textContent = it.file || '—';
      const result = T['tl.result.' + (it.result || 'unknown')] || '';
      r('when').textContent = [fmtTime(it.started), result].filter(Boolean).join(' · ');
      r('meta').textContent = tr('tl.meta', { frames: it.frames, seconds: Math.round(it.seconds), size: fmtSize(it.size) })
        + (it.mode === 'interval' ? ' · ' + tr('tl.mode.interval') : '');
      r('download').href = it.video_url + '?baixar=1';
      r('play').addEventListener('click', () => {
        const video = document.createElement('video');
        video.controls = true;
        video.autoplay = true;
        video.playsInline = true;
        video.poster = it.poster_url;
        video.src = it.video_url;
        $('.tl-media', li).replaceChildren(video);
      });
      r('delete').addEventListener('click', async () => {
        if (!(await confirmDialog($('#tl-confirm'), tr('tl.delete_confirm', { file: it.file || '—' })))) return;
        await api('DELETE', `/api/timelapses/${it.id}`);
        await load();
      });
      return li;
    }

    function render() {
      const printers = [...new Map(items.map((i) => [i.printer_id, i.printer])).entries()];
      filter.hidden = printers.length < 2;
      if (!filter.hidden) filter.replaceChildren(chip(tr('tl.all'), ''), ...printers.map(([id, name]) => chip(name, id)));
      const shown = items.filter((i) => !current || i.printer_id === current);
      $('#tl-empty').hidden = shown.length > 0;
      list.replaceChildren(...shown.map(card));
    }

    async function load() {
      items = await api('GET', '/api/timelapses');
      render();
    }
    await load();
  }

  const page = document.body.dataset.page;
  if (page === 'painel') initPanel();
  if (page === 'timelapses') initTimelapses();
  if (page === 'configurar' || page === 'configuracoes') initConfig();
})();
