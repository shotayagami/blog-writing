#!/usr/bin/env node
// Qiita の記事ページを headless Chrome で開き、崩れを数えて全体のスクリーンショットを撮る。
// 使い方: node layout.mjs <記事の URL> <出力ディレクトリ>   (Node 22 以降。Chrome は環境変数 CHROME で変えられる)
// 調べること: 横にスクロールする表、表の中で折り返したインラインコード、読み込めなかった画像、描かれない埋め込み (mermaid など)。
// 幅は qiita.com の実測 (2026-11-29) に合わせる。1600px で本文 708px、スマートフォンは 390px。
// 終了コード: 0 は問題なし、1 は崩れがある (原稿を直す)、2 は検査そのものの失敗 (ページを開けない、Chrome が動かない、時間切れ)。
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, mkdtempSync, rmSync, readdirSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// 既定は Playwright が入れた chromium-<版> のうち、chrome の実体がある最も新しい版 (版の番号はホストと更新で変わる)
const PW = `${process.env.HOME}/.cache/ms-playwright`;
const pwChrome = () => {
  let dirs = [];
  try { dirs = readdirSync(PW).filter(d => /^chromium-\d+$/.test(d)); } catch {}
  return dirs.sort((a, b) => b.split('-')[1] - a.split('-')[1])
    .map(d => `${PW}/${d}/chrome-linux64/chrome`).find(existsSync);
};
const CHROME = process.env.CHROME ?? pwChrome();
if (!CHROME) { console.error(`Chrome が見つかりません。${PW}/chromium-<版>/chrome-linux64/chrome を置くか、環境変数 CHROME で場所を渡してください`); process.exit(2); }
const VIEWS = [{ name: 'desktop', width: 1600, mobile: false }, { name: 'mobile', width: 390, mobile: true }];
const TIMEOUT_MS = 60000;
const [url, outDir] = process.argv.slice(2);
if (!url || !outDir) { console.error('使い方: node layout.mjs <記事の URL> <出力ディレクトリ>'); process.exit(2); }
mkdirSync(outDir, { recursive: true });

// ページの中で実行する。本文の入れ物は qiita.com では section.it-MdContent .mdContent-inner。
const PROBE = `(async () => {
  const root = document.querySelector('section.it-MdContent .mdContent-inner') || document.querySelector('.it-MdContent');
  if (!root) return JSON.stringify({ error: '本文が見つかりません' });
  const issues = [];
  const label = el => (el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
  // mermaid などの埋め込みは iframe に遅れて描かれ、描き終えると高さが変わる (読み込み直後は 150px、2026-11-30 実測)。
  // 描く前に撮ると図の場所が空白になるので、全体を一度スクロールして読み込ませ、高さが変わって 1 秒落ち着くまで待つ。
  const frames = [...root.querySelectorAll('iframe[src*="/embed-contents/"]')];
  if (frames.length) {
    const height = f => Math.round(f.getBoundingClientRect().height);
    const first = frames.map(height);
    for (let y = 0; y < document.body.scrollHeight; y += innerHeight / 2) { scrollTo(0, y); await new Promise(r => setTimeout(r, 100)); }
    scrollTo(0, 0);
    let prev = '', stable = 0;
    for (let i = 0; i < 60 && stable < 4; i++) {  // 250ms ごとに最大 15 秒
      await new Promise(r => setTimeout(r, 250));
      const now = frames.map(height).join();
      stable = now === prev && frames.every((f, k) => height(f) !== first[k]) ? stable + 1 : 0;
      prev = now;
    }
    // shortcut: 描いた後の高さが偶然 150px と同じ図は描かれていないと数える。誤検知が出たら描画の完了を iframe の中で見る
    frames.forEach((f, k) => { if (height(f) === first[k]) issues.push('埋め込み (mermaid など) が描かれない: ' + f.src); });
  }
  root.querySelectorAll('table').forEach((t, i) => {
    if (t.scrollWidth > t.clientWidth + 1) issues.push('表 ' + (i + 1) + ' が横にスクロールする (' + t.scrollWidth + 'px / ' + t.clientWidth + 'px): ' + label(t));
  });
  root.querySelectorAll('td code, th code').forEach(c => {
    if (c.getClientRects().length > 1) issues.push('表の中のコードが折り返している: ' + label(c));
  });
  // 画像は遅延読み込みなので、すべて読み込ませてから確かめる
  const imgs = [...root.querySelectorAll('img')];
  imgs.forEach(img => { img.loading = 'eager'; });
  await Promise.all(imgs.map(img => img.complete ? null : new Promise(r => { img.onload = img.onerror = r; setTimeout(r, 15000); })));
  imgs.forEach(img => {
    if (!img.complete || img.naturalWidth === 0) issues.push('画像を読み込めない: ' + (img.dataset.canonicalSrc || img.src));
  });
  return JSON.stringify({ width: Math.round(root.getBoundingClientRect().width), issues });
})()`;

const withTimeout = (p, what) => Promise.race([p, new Promise((_, reject) =>
  setTimeout(() => reject(new Error(`${what} が ${TIMEOUT_MS / 1000} 秒で終わりませんでした`)), TIMEOUT_MS).unref())]);

let chrome, profile, ws;
// Chrome は独立したプロセスグループで起動し、終わるときはグループごと止める
const killGroup = sig => { try { process.kill(-chrome.pid, sig); } catch {} };
const cleanup = async () => {
  ws?.close();
  if (chrome && chrome.exitCode === null && chrome.signalCode === null) {
    const exited = new Promise(r => chrome.once('exit', r));
    killGroup('SIGTERM');
    await withTimeout(exited, 'Chrome の終了').catch(() => killGroup('SIGKILL'));
  }
  killGroup('SIGKILL');  // 本体が終わっても残る子プロセス (crashpad など) を止める
  // Chrome の子プロセスが終了後も少し書き込むので、消せなくても止めない
  if (profile) try { rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch { console.error(`作業用のディレクトリを消せませんでした: ${profile}`); }
};
for (const sig of ['SIGINT', 'SIGTERM']) process.once(sig, () => cleanup().finally(() => process.exit(2)));

let code = 0;
try {
  profile = mkdtempSync(join(tmpdir(), 'layout-chrome-'));
  // Chrome のサンドボックスは root では動かないので、root のときだけ外す (外部の埋め込みを含むページを開くため)
  const sandbox = process.getuid?.() === 0 ? ['--no-sandbox'] : [];
  chrome = spawn(CHROME, ['--headless=new', ...sandbox, '--disable-gpu', '--remote-debugging-port=0',
    `--user-data-dir=${profile}`, 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'], detached: true });
  const wsUrl = await withTimeout(new Promise((resolve, reject) => {
    let buf = '';
    chrome.stderr.on('data', d => { buf += d; const m = buf.match(/DevTools listening on (ws:\/\/\S+)/); if (m) resolve(m[1]); });
    chrome.on('error', reject);
    chrome.on('exit', c => reject(new Error(`Chrome が起動しませんでした (${c})`)));
  }), 'Chrome の起動');
  const port = new URL(wsUrl).port;
  const tab = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
  ws = new WebSocket(tab.webSocketDebuggerUrl);
  let seq = 0;
  const pending = new Map(), waiters = [];
  let docs = [];  // ページ本体の応答。navigate が返す loaderId で選び、前のページの通信を拾わない
  const send = (method, params = {}) => withTimeout(new Promise((resolve, reject) => {
    const id = ++seq; pending.set(id, { method, resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  }), method);
  const once = method => withTimeout(new Promise(resolve => waiters.push({ method, resolve })), method);
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      m.error ? p.reject(new Error(`${p.method}: ${m.error.message}`)) : p.resolve(m.result);
    } else if (m.method === 'Network.responseReceived' && m.params.type === 'Document') {
      docs.push(m.params);
    } else {
      const i = waiters.findIndex(w => w.method === m.method);
      if (i >= 0) waiters.splice(i, 1)[0].resolve(m.params);
    }
  };
  ws.onclose = () => pending.forEach(p => p.reject(new Error('Chrome との接続が切れました')));
  await withTimeout(new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; }), 'Chrome への接続');

  await send('Page.enable');
  await send('Network.enable');
  for (const v of VIEWS) {
    await send('Emulation.setDeviceMetricsOverride', { width: v.width, height: 900, deviceScaleFactor: 1, mobile: v.mobile });
    docs = [];
    const loaded = once('Page.loadEventFired');
    const nav = await send('Page.navigate', { url });
    if (nav.errorText) throw new Error(`ページを開けません: ${nav.errorText}`);
    await loaded;
    const res = docs.find(d => d.loaderId === nav.loaderId)?.response;
    if (!res) throw new Error('ページ本体の応答を受け取れませんでした');
    if (res.status !== 200) throw new Error(`HTTP ${res.status} (${res.url})`);
    const out = JSON.parse((await send('Runtime.evaluate', { expression: PROBE, returnByValue: true, awaitPromise: true })).result.value);
    if (out.error) throw new Error(out.error);
    const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    const file = join(outDir, `${v.name}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(`${v.name} (本文 ${out.width}px): ${out.issues.length ? '' : '問題なし'} ${file}`);
    out.issues.forEach(i => console.log('  ' + i));
    if (out.issues.length) code = 1;
  }
} catch (e) {
  console.error(`検査できませんでした: ${e.message}`);
  code = 2;
} finally {
  await cleanup();
}
process.exit(code);
