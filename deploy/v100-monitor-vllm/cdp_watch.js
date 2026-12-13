// 纯空闲观测：每 3s 读一次页面「时钟」与 KV，判断 SSE 是否在推送新帧。
const { spawn } = require('child_process');
const CHROME = 'C:/Users/Administrator/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe';
const PORT = 9345;
const PAGE = 'http://192.168.1.53:8770/';
const UD = 'C:/Users/Administrator/AppData/Local/Temp/cdp-watch-' + Date.now();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function jget(p) {
  for (let i = 0; i < 60; i++) { try { const r = await fetch('http://127.0.0.1:' + PORT + p); if (r.ok) return await r.json(); } catch (e) {} await sleep(300); }
  throw new Error('devtools 未就绪');
}
function cdp(ws) {
  let id = 0; const pend = new Map();
  ws.addEventListener('message', (ev) => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); } });
  return (method, params) => new Promise((res, rej) => { const mid = ++id; pend.set(mid, { res, rej }); ws.send(JSON.stringify({ id: mid, method, params: params || {} })); });
}

(async () => {
  const child = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-sandbox', '--remote-debugging-port=' + PORT, '--user-data-dir=' + UD, '--window-size=1400,1000', PAGE], { stdio: 'ignore' });
  try {
    await jget('/json/version');
    const list = await jget('/json/list');
    const t = list.find((x) => x.type === 'page' && x.url.indexOf('8770') >= 0) || list[0];
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej); });
    const send = cdp(ws);
    await send('Runtime.enable');
    await send('Page.enable');
    const expr = `JSON.stringify({clock:(document.getElementById('chipClock')||{}).textContent, conn:(document.getElementById('txtConn')||{}).textContent, stale:document.body.className, kv:(document.getElementById('sBatch')||{}).textContent, gpu0:(document.getElementById('g0pw')||{}).textContent, dec:(document.getElementById('sDec')||{}).textContent, err:(window.__lastErr||null)})`;
    for (let i = 0; i < 5; i++) {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
      console.log(i, r.result.value);
      await sleep(3000);
    }
    // 顺带抓一次页面内异常
    const e2 = await send('Runtime.evaluate', { expression: 'window.__renderErr || "none"', returnByValue: true });
    console.log('renderErr:', e2.result.value);
    ws.close();
  } catch (e) { console.log('FAIL', e.message); }
  finally { try { child.kill(); } catch (e) {} process.exit(0); }
})();
