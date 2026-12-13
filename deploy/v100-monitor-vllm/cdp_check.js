// 用 CDP 驱动本机 Chromium 真实渲染 8770 页面，在请求进行中取样 + 截图。
const { spawn } = require('child_process');
const fs = require('fs');

const CHROME = 'C:/Users/Administrator/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe';
const PORT = 9337;
const PAGE = 'http://192.168.1.53:8770/';
const OUT = 'D:/28_DeepSeek_Harness/v100主机项目文件/deploy/v100-monitor-vllm';
const UD = 'C:/Users/Administrator/AppData/Local/Temp/cdp-v100-' + Date.now();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function jget(path) {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch('http://127.0.0.1:' + PORT + path);
      if (r.ok) return await r.json();
    } catch (e) {}
    await sleep(300);
  }
  throw new Error('devtools 未就绪');
}

function cdp(ws) {
  let id = 0;
  const pend = new Map();
  ws.addEventListener('message', (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.id && pend.has(m.id)) {
      const { res, rej } = pend.get(m.id);
      pend.delete(m.id);
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
    }
  });
  return (method, params) => new Promise((res, rej) => {
    const mid = ++id;
    pend.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
  });
}

const EXPR = `JSON.stringify({
  preLabel: (document.getElementById('sPreK')||{}).textContent,
  dec: (document.getElementById('sDec')||{}).textContent,
  pre: (document.getElementById('sPre')||{}).textContent,
  run: (document.getElementById('sRun')||{}).textContent,
  batchK: (document.getElementById('sBatchK')||{}).textContent,
  batch: (document.getElementById('sBatch')||{}).textContent,
  phase: (document.getElementById('sPhase')||{}).innerText,
  thrAt: (document.getElementById('thrAt')||{}).textContent,
  reqLine: (document.getElementById('reqLine')||{}).innerText,
  ctxNow: (document.getElementById('ctxNow')||{}).textContent,
  ctxHour: (document.getElementById('ctxHour')||{}).textContent,
  ctxToday: (document.getElementById('ctxToday')||{}).textContent,
  ctxHit: (document.getElementById('ctxHit')||{}).textContent,
  ctxRows: (document.getElementById('ctxRows')||{}).textContent,
  stale: document.body.className
})`;

(async () => {
  const child = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-sandbox', '--hide-scrollbars',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + UD,
    '--window-size=1700,1250', PAGE,
  ], { stdio: 'ignore' });

  try {
    const v = await jget('/json/version');
    const list = await jget('/json/list');
    const t = list.find((x) => x.type === 'page' && x.url.indexOf('8770') >= 0) || list[0];
    if (!t) throw new Error('没有 page target');

    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.addEventListener('open', res);
      ws.addEventListener('error', rej);
    });
    const send = cdp(ws);
    await send('Page.enable');
    await send('Runtime.enable');

    for (const [ms, tag] of [[8000, 'prefill'], [20000, 'decode']]) {
      await sleep(ms === 8000 ? 8000 : 12000);
      const r = await send('Runtime.evaluate', { expression: EXPR, returnByValue: true, awaitPromise: false });
      const val = r.result && r.result.value ? JSON.parse(r.result.value) : null;
      console.log('=== 采样[' + tag + '] ===');
      console.log(JSON.stringify(val, null, 1));
      const shot = await send('Page.captureScreenshot', { format: 'png' });
      const f = OUT + '/page-' + tag + '.png';
      fs.writeFileSync(f, Buffer.from(shot.data, 'base64'));
      console.log('截图:', f, fs.statSync(f).size, 'bytes');
    }
    ws.close();
  } catch (e) {
    console.log('FAIL', e.message);
  } finally {
    try { child.kill(); } catch (e) {}
    process.exit(0);
  }
})();
