(async () => {
  // 阶段 1：打开 __PH__ 面板，导航到 __ISO__ 所在年月，返回目标日期的真实坐标。
  //
  // 三个必须的防御（都是实测踩出来的）：
  //   1. TDesign 的日期 cell 只认 trusted 鼠标事件 —— el.click() 后 input 不变，
  //      所以本函数不点日，只返回坐标交给真实点击。
  //   2. .t-select-option 是全局查询，两个面板各有 23 个年份项，
  //      不加 scope 会点到另一个面板的选项（实测年份被设成 2020，整月 disabled）。
  //   3. panel() 必须按几何位置绑定目标 input —— 页面上同时存在两个面板实例。
  const PH = "__PH__", ISO = "__ISO__";
  const [Y, M, D] = ISO.split('-').map(Number);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const trace = [];

  const findInput = () => [...document.querySelectorAll('input')]
    .find(i => i.placeholder === PH && i.getClientRects().length);

  // 在可见面板中，取水平位置最接近目标 input 的那个
  const panelFor = () => {
    const el = findInput();
    const ex = el ? el.getBoundingClientRect().x : null;
    const vis = [...document.querySelectorAll('.t-date-picker__panel')]
      .filter(p => p.getClientRects().length);
    if (!vis.length) return null;
    if (ex === null) return vis[0];
    let best = vis[0], bestD = Infinity;
    for (const p of vis) {
      const d = Math.abs(p.getBoundingClientRect().x - ex);
      if (d < bestD) { bestD = d; best = p; }
    }
    return best;
  };
  const panelWait = async (maxMs = 1500) => {
    const t0 = Date.now();
    for (;;) {
      const p = panelFor();
      if (p) return p;
      if (Date.now() - t0 >= maxMs) return null;
      await sleep(90);
    }
  };

  const fire = el => {
    el.focus();
    const o = { bubbles: true, cancelable: true, view: window };
    el.dispatchEvent(new PointerEvent('pointerdown', Object.assign({ pointerId: 1, isPrimary: true }, o)));
    el.dispatchEvent(new MouseEvent('mousedown', o));
    el.dispatchEvent(new PointerEvent('pointerup', Object.assign({ pointerId: 1, isPrimary: true }, o)));
    el.dispatchEvent(new MouseEvent('mouseup', o));
    el.click();
  };
  const esc = async () => {
    const t = document.activeElement || document.body;
    for (const n of [t, document, document.body]) {
      n.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
    }
    await sleep(240);
  };
  const open = async () => {
    for (let a = 0; a < 4; a++) {
      await esc();
      const el = findInput();
      if (!el) return false;
      fire(el);
      await sleep(560);
      if (panelFor()) return true;
    }
    return false;
  };

  const headerYM = p => {
    if (!p) return null;
    const y = p.querySelector('.t-date-picker__header-controller-year input');
    const m = p.querySelector('.t-date-picker__header-controller-month input');
    return y && m ? y.value.trim() + '/' + m.value.trim() : null;
  };

  // 只取"当前可见 dropdown"里的选项，避免跨面板误点
  const visibleOpts = want => {
    const dds = [...document.querySelectorAll('.t-select__dropdown')]
      .filter(e => e.getClientRects().length);
    const scope = dds.length ? dds[dds.length - 1] : null;
    if (!scope) return [];
    return [...scope.querySelectorAll('.t-select-option')]
      .filter(e => e.getClientRects().length && e.textContent.trim() === want);
  };

  const pick = async (cls, want) => {
    for (let a = 0; a < 5; a++) {
      const p = await panelWait();
      if (!p) { trace.push('pick:' + want + ':nopanel'); return false; }
      const wrap = p.querySelector(cls);
      if (!wrap) { trace.push('pick:' + want + ':nowrap'); return false; }
      const cur = wrap.querySelector('input');
      if (cur && cur.value.trim() === want) return true;
      fire(cur || wrap);
      await sleep(480);
      const opts = visibleOpts(want);
      if (!opts.length) {
        const ddOpen = [...document.querySelectorAll('.t-select__dropdown')]
          .some(e => e.getClientRects().length);
        trace.push('pick:' + want + ':opts0:dd=' + (ddOpen ? 1 : 0));
        if (ddOpen) { await esc(); return false; }   // 下拉开着却没目标（越界），关掉重来
        await sleep(280);
        continue;
      }
      fire(opts[0]);
      await sleep(560);
      const p2 = await panelWait();
      const cur2 = p2 && p2.querySelector(cls + ' input');
      if (cur2 && cur2.value.trim() === want) return true;
      trace.push('pick:' + want + ':revert@' + headerYM(p2));
      await sleep(240);
    }
    return false;
  };

  if (!await open()) return { ok: false, err: 'panel not open', ph: PH, trace };
  trace.push('open@' + headerYM(await panelWait()));

  const yOk = await pick('.t-date-picker__header-controller-year', String(Y));
  trace.push('y=' + yOk + '@' + headerYM(panelFor()));
  if (!yOk) return { ok: false, err: 'year failed', ph: PH, trace };

  const mOk = await pick('.t-date-picker__header-controller-month', M + ' 月');
  trace.push('m=' + mOk + '@' + headerYM(panelFor()));
  if (!mOk) return { ok: false, err: 'month failed', ph: PH, trace };

  const p = await panelWait(700);
  if (!p) return { ok: false, err: 'panel gone', ph: PH, trace };
  const cells = [...p.querySelectorAll('.t-date-picker__cell')]
    .filter(c => String(c.className).indexOf('additional') < 0);
  const cell = cells.find(c => parseInt(c.textContent.trim(), 10) === D);
  if (!cell) return { ok: false, err: 'no cell', ph: PH, d: D, trace };
  if (/disabled/.test(String(cell.className))) {
    const en = cells.filter(c => !/disabled/.test(String(c.className)))
      .map(c => c.textContent.trim());
    return {
      ok: false, err: 'cell disabled', ph: PH, d: D, ym: headerYM(p),
      enabled: en.slice(0, 40), trace
    };
  }
  const r = cell.getBoundingClientRect();
  // 等面板静止再返回坐标：选完年/月后面板会重绘，坐标在 1 秒内可能还在变。
  // 上层拿到漂移坐标会点到相邻日期（实测把 2027-06-15 点成 2027-10-12）。
  let prevKey = '', stable = 0;
  for (let i = 0; i < 14; i++) {
    const cur = [...p.querySelectorAll('.t-date-picker__cell')]
      .filter(c => String(c.className).indexOf('additional') < 0)
      .find(c => parseInt(c.textContent.trim(), 10) === D);
    const rr = cur ? cur.getBoundingClientRect() : null;
    const key = rr ? Math.round(rr.x) + ',' + Math.round(rr.y) : 'none';
    if (key === prevKey && key !== 'none') { stable++; if (stable >= 2) break; }
    else stable = 0;
    prevKey = key;
    await sleep(130);
  }
  const cell2 = [...p.querySelectorAll('.t-date-picker__cell')]
    .filter(c => String(c.className).indexOf('additional') < 0)
    .find(c => parseInt(c.textContent.trim(), 10) === D) || cell;
  const r2 = cell2.getBoundingClientRect();
  const cur = findInput();
  return {
    ok: true, nav: true, ph: PH, want: ISO, ym: headerYM(p),
    before: cur ? cur.value : null,
    x: Math.round(r2.x + r2.width / 2), y: Math.round(r2.y + r2.height / 2),
    cellCls: String(cell2.className), stable: stable >= 2, trace
  };
})()
