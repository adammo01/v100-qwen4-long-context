// CDP 驱动本机 Chromium 渲染 8770 页面；脚本自己发请求，保证取样时引擎在跑。
const { spawn } = require('child_process');
const fs = require('fs');

const CHROME = 'C:/Users/Administrator/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe';
const PORT = 9341;
const PAGE = 'http://192.168.1.53:8770/';
const LLM = 'http://192.168.1.53:8084/v1/chat/completions';
const OUT = 'D:/28_DeepSeek_Harness/v100主机项目文件/deploy/v100-monitor-vllm';
const UD = 'C:/Users/Administrator/AppData/Local/Temp/cdp-v100-' + Date.now();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function jget(path) {
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch('http://127.0.0.1:' + PORT + path); if (r.ok) return await r.json(); } catch (e) {}
    await sleep(300);
  }
  throw new Error('devtools 未就绪');
}

function cdp(ws) {
  let id = 0; const pend = new Map();
  ws.addEventListener('message', (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id);
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); }
  });
  return (method, params) => new Promise((res, rej) => {
    const mid = ++id; pend.set(mid, { res, rej }); ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
  });
}

const EXPR = `JSON.stringify({
  preLabel:(document.getElementById('sPreK')||{}).textContent,
  dec:(document.getElementById('sDec')||{}).textContent,
  pre:(document.getElementById('sPre')||{}).textContent,
  run:(document.getElementById('sRun')||{}).textContent,
  batchK:(document.getElementById('sBatchK')||{}).textContent,
  batch:(document.getElementById('sBatch')||{}).textContent,
  phase:(document.getElementById('sPhase')||{}).innerText,
  reqLine:(document.getElementById('reqLine')||{}).innerText,
  ctxNow:(document.getElementById('ctxNow')||{}).textContent,
  ctxHour:(document.getElementById('ctxHour')||{}).textContent,
  ctxRows:(document.getElementById('ctxRows')||{}).textContent
})`;

async function fire(tag) {
  const uniq = Date.now().toString(36);
  const text = ('编号序列 戊' + tag + ' ' + uniq + ' ').repeat(12000);
  const body = { model: 'Qwen4-35B-A3B-NVFP4', messages: [{ role: 'user', content: text + '\n\n用 400 字说明上面文本的构成。' }], max_tokens: 1500, temperature: 0 };
  const t0 = Date.now();
  try {
    const r = await fetch(LLM, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    console.log('请求完成 %d ms  usage=%s', Date.now() - t0, JSON.stringify(j.usage).slice(0, 160));
  } catch (e) { console.log('请求失败', e.message); }
}

(async () => {
  const child = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-sandbox', '--hide-scrollbars',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + UD, '--window-size=1700,1250', PAGE], { stdio: 'ignore' });
  try {
    await jget('/json/version');
    const list = await jget('/json/list');
    const t = list.find((x) => x.type === 'page' && x.url.indexOf('8770') >= 0) || list[0];
    const ws = new WebSocket(t.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej); });
    const send = cdp(ws);
    await send('Page.enable');
    await send('Runtime.enable');
    await sleep(3000);

    fire('A');            // 不 await：取样时请求应在进行中
    await sleep(6000);
    let r = await send('Runtime.evaluate', { expression: EXPR, returnByValue: true });
    console.log('=== 采样[prefill] ===');
    console.log(JSON.stringify(JSON.parse(r.result.value), null, 1));
    let s = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(OUT + '/page-prefill.png', Buffer.from(s.data, 'base64'));

    await sleep(11000);
    r = await send('Runtime.evaluate', { expression: EXPR, returnByValue: true });
    console.log('=== 采样[decode] ===');
    console.log(JSON.stringify(JSON.parse(r.result.value), null, 1));
    s = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(OUT + '/page-decode.png', Buffer.from(s.data, 'base64'));
    console.log('截图已写:', OUT);
    ws.close();
  } catch (e) {
    console.log('FAIL', e.message);
  } finally {
    try { child.kill(); } catch (e) {}
    process.exit(0);
  }
})();
