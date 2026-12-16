"""Dot web UI: Customer Chat (/) and Owner Inbox (/owner).

Served directly by app.py (on Modal) and by workflow.py (local proxy connected to the live Modal backend).
"""

_CUSTOMER_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dot · Order Chat</title>
<link rel="icon" type="image/png" href="/logo.png">
<style>
  :root {
    --bg: #f6f6f3;
    --surface: #ffffff;
    --ink: #0d0d0d;
    --muted: #6b6b66;
    --line: #e5e5e0;
    --soft: #f0f0ec;
    --ok: #147a4b;
    --radius: 16px;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    margin: 0;
    font: 15px/1.45 -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    color: var(--ink);
    background: var(--bg);
    display: flex;
    justify-content: center;
    padding: 0;
  }
  .shell {
    width: 100%;
    max-width: 520px;
    height: 100dvh;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    border-left: 1px solid var(--line);
    border-right: 1px solid var(--line);
  }
  header {
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    background: var(--surface);
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .logo {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    border: 1px solid var(--line);
    object-fit: cover;
    background: #fff;
    flex-shrink: 0;
  }
  .brand-text b {
    display: block;
    font-size: 16px;
    letter-spacing: -0.02em;
    line-height: 1.15;
  }
  .brand-text small {
    color: var(--muted);
    font-size: 12px;
    display: block;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .header-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }
  .pill-btn {
    border: 1px solid var(--line);
    background: var(--surface);
    color: var(--ink);
    border-radius: 999px;
    padding: 6px 11px;
    font: 500 12px/1 inherit;
    cursor: pointer;
    text-decoration: none;
    transition: background .15s, border-color .15s;
  }
  .pill-btn:hover { background: var(--soft); border-color: #cfcfc8; }
  .menu-drawer {
    display: none;
    border-bottom: 1px solid var(--line);
    background: #fafaf8;
    padding: 12px 16px;
    max-height: 220px;
    overflow-y: auto;
  }
  .menu-drawer.open { display: block; }
  .menu-title {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: .06em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 8px;
  }
  .menu-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }
  .menu-item {
    border: 1px solid var(--line);
    background: var(--surface);
    border-radius: 10px;
    padding: 8px 10px;
    text-align: left;
    cursor: pointer;
    font: inherit;
    transition: border-color .15s, background .15s;
  }
  .menu-item:hover { border-color: var(--ink); background: #fff; }
  .menu-item b { display: block; font-size: 13px; font-weight: 600; }
  .menu-item span { font-size: 12px; color: var(--muted); }
  #log {
    flex: 1;
    overflow-y: auto;
    padding: 18px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    background: var(--bg);
  }
  .msg {
    max-width: 84%;
    padding: 10px 14px;
    border-radius: var(--radius);
    white-space: pre-wrap;
    word-wrap: break-word;
    font-size: 14.5px;
  }
  .bot {
    align-self: flex-start;
    background: var(--surface);
    border: 1px solid var(--line);
    border-bottom-left-radius: 4px;
  }
  .me {
    align-self: flex-end;
    background: var(--ink);
    color: #fff;
    border-bottom-right-radius: 4px;
  }
  .note {
    align-self: center;
    color: var(--muted);
    font-size: 12.5px;
    background: rgba(13, 13, 13, 0.04);
    padding: 5px 12px;
    border-radius: 999px;
  }
  .choices {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
  }
  .choices button {
    border: 1px solid var(--ink);
    color: var(--ink);
    background: #fff;
    border-radius: 999px;
    padding: 5px 12px;
    font: 500 13px/1.2 inherit;
    cursor: pointer;
    transition: background .15s, color .15s;
  }
  .choices button:hover:not(:disabled) { background: var(--ink); color: #fff; }
  .choices button:disabled { opacity: .4; cursor: default; }
  .typing {
    color: var(--muted);
    font-size: 12.5px;
    padding: 2px 16px 6px;
    min-height: 22px;
    background: var(--bg);
  }
  form {
    display: flex;
    gap: 8px;
    padding: 10px 12px;
    border-top: 1px solid var(--line);
    background: var(--surface);
    align-items: center;
  }
  input {
    flex: 1;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 10px 15px;
    font: inherit;
    outline: none;
    background: var(--bg);
    color: var(--ink);
  }
  input:focus { border-color: var(--ink); background: #fff; }
  .round {
    width: 40px;
    height: 40px;
    border-radius: 50%;
    border: 1px solid var(--ink);
    background: var(--ink);
    color: #fff;
    font-size: 16px;
    cursor: pointer;
    display: grid;
    place-items: center;
    flex-shrink: 0;
    transition: opacity .15s, transform .1s;
  }
  .round.ghost {
    background: #fff;
    color: var(--ink);
    border-color: var(--line);
  }
  .round.ghost:hover { border-color: var(--ink); }
  .round.rec { background: #c53030; border-color: #c53030; color: #fff; animation: pulse 1s infinite; }
  @keyframes pulse { 50% { opacity: .55; } }
</style>
</head>
<body>
<div class="shell">
  <header>
    <div class="brand">
      <img src="/logo.png" alt="Dot" class="logo">
      <div class="brand-text">
        <b>Dot</b>
        <small id="who">Click &amp; collect · order assistant</small>
      </div>
    </div>
    <div class="header-actions">
      <button type="button" class="pill-btn" id="menuBtn">Menu</button>
      <button type="button" class="pill-btn" id="newChatBtn">New Chat</button>
      <a class="pill-btn" href="/owner">Owner ↗</a>
    </div>
  </header>

  <div class="menu-drawer" id="menuDrawer">
    <div class="menu-title">Today's Menu (tap to add)</div>
    <div class="menu-grid" id="menuGrid"></div>
  </div>

  <div id="log"></div>
  <div class="typing" id="typing"></div>

  <form id="f">
    <input id="t" autocomplete="off" placeholder="Enter your phone number to start…">
    <button type="button" class="round ghost" id="mic" title="Voice note" aria-label="Voice note"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg></button>
    <button type="submit" class="round" title="Send" aria-label="Send"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg></button>
  </form>
</div>

<script>
const log = document.getElementById('log');
const t = document.getElementById('t');
const typing = document.getElementById('typing');
const who = document.getElementById('who');
const menuBtn = document.getElementById('menuBtn');
const menuDrawer = document.getElementById('menuDrawer');
const menuGrid = document.getElementById('menuGrid');
const newChatBtn = document.getElementById('newChatBtn');

let user = localStorage.getItem('dot_phone') || localStorage.getItem('shopagent_phone') || '';
let waitTimer = null;
let polling = false;

function add(cls, text, choices) {
  const d = document.createElement('div');
  d.className = 'msg ' + cls;
  d.textContent = text;
  if (choices && choices.length) {
    const c = document.createElement('div');
    c.className = 'choices';
    for (const ch of choices) {
      const b = document.createElement('button');
      b.textContent = ch.title;
      b.onclick = () => {
        c.querySelectorAll('button').forEach(x => x.disabled = true);
        add('me', ch.title);
        post({choice: ch.id});
      };
      c.appendChild(b);
    }
    d.appendChild(c);
  }
  log.appendChild(d);
  log.scrollTop = log.scrollHeight;
}

function waiting(on) {
  clearTimeout(waitTimer);
  typing.textContent = on ? 'Dot is typing…' : '';
  if (on) waitTimer = setTimeout(() => { typing.textContent = ''; }, 12000);
}

async function post(body) {
  waiting(true);
  try {
    const r = await fetch('/api/send', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({user, ...body})
    });
    const data = await r.json().catch(() => ({}));
    if (data && data.suppressed) {
      waiting(false);
    }
  } catch (e) {
    waiting(false);
  }
}

async function poll() {
  if (!user) { polling = false; return; }
  polling = true;
  try {
    const r = await fetch('/api/inbox?user=' + encodeURIComponent(user));
    const msgs = await r.json();
    for (const m of msgs) {
      if (m.transcript !== undefined) {
        add('note', 'Voice note: "' + m.transcript + '"');
        continue;
      }
      waiting(false);
      add('bot', m.text, m.choices);
    }
  } catch (e) {}
  setTimeout(poll, 1200);
}

async function loadMenu() {
  try {
    const r = await fetch('/api/menu');
    const items = await r.json();
    menuGrid.innerHTML = '';
    for (const m of items) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'menu-item';
      btn.innerHTML = '<b></b><span></span>';
      btn.querySelector('b').textContent = m.name;
      btn.querySelector('span').textContent = '£' + Number(m.price).toFixed(2) + ' / ' + (m.unit || 'item');
      btn.onclick = () => {
        if (!user) { t.focus(); return; }
        t.value = t.value ? (t.value + ', 1 ' + m.name) : ('Hi, I would like 1 ' + m.name);
        menuDrawer.classList.remove('open');
        t.focus();
      };
      menuGrid.appendChild(btn);
    }
  } catch (e) {}
}

menuBtn.onclick = () => {
  menuDrawer.classList.toggle('open');
  if (menuDrawer.classList.contains('open') && !menuGrid.children.length) loadMenu();
};

newChatBtn.onclick = async () => {
  if (user) {
    try {
      await fetch('/api/new-chat', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({user})
      });
    } catch (e) {}
  }
  waiting(false);
  log.innerHTML = '';
  if (user) {
    add('note', 'New chat started');
    add('bot', 'Hi! What can I get for you from Dot today?');
  } else {
    add('bot', 'Hi! Welcome to Dot. Enter your phone number so we can recognise your orders.');
  }
};

document.getElementById('f').onsubmit = e => {
  e.preventDefault();
  const v = t.value.trim();
  if (!v) return;
  t.value = '';
  if (!user) {
    user = v;
    localStorage.setItem('dot_phone', v);
    t.placeholder = 'Ask about the menu or place an order…';
    who.textContent = 'Customer · ' + v;
    add('bot', 'Thanks! What would you like from Dot today? You can type or send a voice note.');
    if (!polling) poll();
    return;
  }
  add('me', v);
  post({text: v});
};

let rec = null, chunks = [];
const mic = document.getElementById('mic');
const MIC_SVG = mic.innerHTML;
mic.onclick = async () => {
  if (!user) { add('bot', 'Please enter your phone number first.'); return; }
  if (rec && rec.state === 'recording') { rec.stop(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio: true});
    rec = new MediaRecorder(stream);
    chunks = [];
    rec.ondataavailable = e => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach(x => x.stop());
      mic.classList.remove('rec');
      mic.innerHTML = MIC_SVG;
      const blob = new Blob(chunks, {type: rec.mimeType});
      add('me', 'Voice note');
      waiting(true);
      await fetch('/api/voice?user=' + encodeURIComponent(user), {method: 'POST', body: blob});
    };
    rec.start();
    mic.classList.add('rec');
    mic.textContent = '■';
  } catch (e) {
    add('note', 'Microphone permission is required for voice notes.');
  }
};

loadMenu();
if (user) {
  who.textContent = 'Customer · ' + user;
  t.placeholder = 'Ask about the menu or place an order…';
  add('bot', 'Welcome back to Dot. What can I get for you today?');
  poll();
} else {
  add('bot', 'Hi! Welcome to Dot. Enter your phone number so we can recognise your orders.');
}
</script>
</body>
</html>"""


_OWNER_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dot · Owner Inbox</title>
<link rel="icon" type="image/png" href="/logo.png">
<style>
  :root {
    --bg: #f6f6f3;
    --surface: #ffffff;
    --ink: #0d0d0d;
    --muted: #6b6b66;
    --line: #e5e5e0;
    --soft: #f0f0ec;
    --ok-bg: #eaf7f0; --ok-ink: #126b42;
    --warn-bg: #fef5e7; --warn-ink: #9a5b07;
    --info-bg: #eef4ff; --info-ink: #1d4ed8;
    --err-bg: #fdeeee; --err-ink: #b42318;
    --radius: 14px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    color: var(--ink);
    background: var(--bg);
  }
  .topbar {
    position: sticky;
    top: 0;
    z-index: 20;
    background: rgba(255,255,255,.94);
    backdrop-filter: blur(8px);
    border-bottom: 1px solid var(--line);
  }
  .topbar-inner {
    max-width: 1160px;
    margin: 0 auto;
    padding: 12px 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .logo {
    width: 34px; height: 34px; border-radius: 50%;
    border: 1px solid var(--line); object-fit: cover; background: #fff;
  }
  .brand b { font-size: 16px; letter-spacing: -0.02em; }
  .brand span { color: var(--muted); font-size: 13px; margin-left: 6px; }
  .top-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .live-pill {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 5px 10px; border-radius: 999px;
    background: var(--ok-bg); color: var(--ok-ink);
    font-size: 12px; font-weight: 500;
  }
  .live-dot {
    width: 7px; height: 7px; border-radius: 50%; background: var(--ok-ink);
    animation: blink 2s infinite;
  }
  @keyframes blink { 50% { opacity: .35; } }
  .btn {
    border: 1px solid var(--line);
    background: var(--surface);
    color: var(--ink);
    border-radius: 999px;
    padding: 7px 13px;
    font: 500 13px/1 inherit;
    cursor: pointer;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: background .15s, border-color .15s, color .15s;
  }
  .btn:hover:not(:disabled) { background: var(--soft); border-color: #c8c8c0; }
  .btn:disabled { opacity: .45; cursor: default; }
  .btn.primary { background: var(--ink); color: #fff; border-color: var(--ink); }
  .btn.primary:hover:not(:disabled) { background: #262626; }
  .btn.confirm { background: var(--ok-ink); color: #fff; border-color: var(--ok-ink); }
  .btn.confirm:hover:not(:disabled) { background: #0e5635; }
  .btn.decline { background: #fff; color: var(--err-ink); border-color: #f3c4c0; }
  .btn.decline:hover:not(:disabled) { background: var(--err-bg); border-color: var(--err-ink); }

  .wrap { max-width: 1160px; margin: 0 auto; padding: 20px; }

  .kpis {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }
  .kpi {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 14px 16px;
  }
  .kpi small { color: var(--muted); font-size: 12px; display: block; margin-bottom: 4px; }
  .kpi b { font-size: 22px; letter-spacing: -0.02em; display: block; }
  .kpi .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }

  .tabs {
    display: flex;
    gap: 6px;
    border-bottom: 1px solid var(--line);
    margin-bottom: 16px;
  }
  .tab {
    border: 0;
    background: none;
    padding: 10px 14px;
    font: 500 13.5px/1 inherit;
    color: var(--muted);
    cursor: pointer;
    border-bottom: 2px solid transparent;
    margin-bottom: -1px;
  }
  .tab.active { color: var(--ink); border-bottom-color: var(--ink); }

  .panel { display: none; }
  .panel.active { display: block; }

  .inbox-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 330px;
    gap: 16px;
    align-items: start;
  }
  .filters {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }
  .chip {
    border: 1px solid var(--line);
    background: var(--surface);
    color: var(--muted);
    border-radius: 999px;
    padding: 5px 11px;
    font: 500 12.5px/1.2 inherit;
    cursor: pointer;
  }
  .chip.active { background: var(--ink); color: #fff; border-color: var(--ink); }

  .orders-list { display: flex; flex-direction: column; gap: 12px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 16px;
  }
  .card.needs-action { border-left: 4px solid var(--ink); }
  .card-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: 10px;
  }
  .order-id { font-weight: 700; font-size: 15px; letter-spacing: -0.01em; }
  .meta { color: var(--muted); font-size: 12.5px; }
  .badge {
    display: inline-flex; align-items: center;
    padding: 3px 9px; border-radius: 999px;
    font-size: 11.5px; font-weight: 600; text-transform: uppercase; letter-spacing: .03em;
  }
  .b-new { background: var(--warn-bg); color: var(--warn-ink); }
  .b-accepted { background: var(--info-bg); color: var(--info-ink); }
  .b-ready { background: var(--ok-bg); color: var(--ok-ink); }
  .b-done { background: var(--soft); color: var(--muted); }
  .b-rejected { background: var(--err-bg); color: var(--err-ink); }
  .b-awaiting_slot { background: var(--soft); color: var(--muted); }

  .items-box {
    background: #fafaf8;
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 10px 12px;
    margin: 10px 0;
  }
  .item-row {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    font-size: 13.5px;
    padding: 2px 0;
  }
  .total-row {
    display: flex;
    justify-content: space-between;
    border-top: 1px solid var(--line);
    margin-top: 6px;
    padding-top: 6px;
    font-weight: 700;
  }
  .note-box {
    font-size: 12.5px;
    color: var(--muted);
    margin: 6px 0 10px;
  }
  .flag-box {
    font-size: 12px;
    color: var(--warn-ink);
    background: var(--warn-bg);
    padding: 6px 10px;
    border-radius: 8px;
    margin-bottom: 10px;
  }
  .card-actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
    margin-top: 10px;
  }

  .sidebar {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .sidebar h3 { margin: 0; font-size: 14px; }
  .feed {
    max-height: 290px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px;
    background: var(--bg);
    border-radius: 10px;
    border: 1px solid var(--line);
    min-height: 120px;
  }
  .feed-item {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 8px 10px;
    font-size: 12.5px;
    white-space: pre-wrap;
  }
  .cmd-form { display: flex; gap: 6px; }
  .cmd-form input {
    flex: 1;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 8px 12px;
    font: inherit;
    font-size: 13px;
    outline: none;
  }
  .cmd-form input:focus { border-color: var(--ink); }
  .tool-row { display: flex; gap: 6px; flex-wrap: wrap; }

  .table-wrap {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    overflow-x: auto;
  }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 10px 12px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap; }
  th { background: #fafaf8; font-weight: 600; font-size: 12px; color: var(--muted); }
  td.wrap-cell { white-space: normal; min-width: 180px; }

  .pipeline {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
  }
  .stage {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .stage-num {
    width: 24px; height: 24px; border-radius: 50%;
    background: var(--ink); color: #fff;
    display: grid; place-items: center;
    font-size: 12px; font-weight: 700;
  }
  .stage h4 { margin: 0; font-size: 14.5px; }
  .stage p { margin: 0; font-size: 12.5px; color: var(--muted); }
  .stage-stat {
    margin-top: auto;
    padding-top: 8px;
    border-top: 1px solid var(--line);
    font-size: 12px;
    font-weight: 600;
  }
  .empty {
    text-align: center;
    padding: 36px 20px;
    color: var(--muted);
    background: var(--surface);
    border: 1px dashed var(--line);
    border-radius: var(--radius);
  }
  .toast {
    position: fixed;
    bottom: 18px;
    right: 18px;
    background: var(--ink);
    color: #fff;
    padding: 10px 14px;
    border-radius: 10px;
    font-size: 13px;
    opacity: 0;
    pointer-events: none;
    transition: opacity .2s;
    z-index: 50;
  }
  .toast.show { opacity: 1; }

  @media (max-width: 900px) {
    .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .inbox-grid { grid-template-columns: 1fr; }
    .pipeline { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<div class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <img src="/logo.png" alt="Dot" class="logo">
      <div><b>Dot</b><span>Owner Inbox</span></div>
    </div>
    <div class="top-actions">
      <span class="live-pill"><span class="live-dot"></span><span id="pollLabel">Live · 3s</span></span>
      <button type="button" class="btn" id="refreshBtn">Refresh</button>
      <a class="btn" href="/">Customer Chat ↗</a>
    </div>
  </div>
</div>

<div class="wrap">
  <div class="kpis">
    <div class="kpi"><small>Needs Action</small><b id="kpiNew">0</b><div class="sub">New orders awaiting review</div></div>
    <div class="kpi"><small>Open Orders</small><b id="kpiOpen">0</b><div class="sub">New · Accepted · Ready</div></div>
    <div class="kpi"><small>Today's Revenue</small><b id="kpiRev">£0.00</b><div class="sub" id="kpiOrders">0 orders today</div></div>
    <div class="kpi"><small>Best Seller</small><b id="kpiBest">—</b><div class="sub" id="kpiMenu">Menu synced</div></div>
  </div>

  <div class="tabs">
    <button type="button" class="tab active" data-tab="orders">Orders Inbox</button>
    <button type="button" class="tab" data-tab="sheets">Order Sheet Tracker</button>
    <button type="button" class="tab" data-tab="workflow">Agentic Workflow</button>
  </div>

  <div class="panel active" id="panel-orders">
    <div class="inbox-grid">
      <div>
        <div class="filters" id="filters"></div>
        <div class="orders-list" id="ordersList"></div>
      </div>

      <aside class="sidebar">
        <h3>Owner Console</h3>
        <div class="feed" id="feed">
          <div class="meta">Live notifications and command responses appear here.</div>
        </div>
        <form class="cmd-form" id="cmdForm">
          <input id="cmdInput" autocomplete="off" placeholder="e.g. accept 101, ready 101, summary">
          <button type="submit" class="btn primary">Send</button>
        </form>
        <div class="tool-row">
          <label class="btn" style="cursor:pointer">
            Upload Menu (.xlsx/.csv)
            <input type="file" id="menuFile" accept=".xlsx,.csv" hidden>
          </label>
          <button type="button" class="btn" id="syncBtn">Sync Sheet</button>
        </div>
      </aside>
    </div>
  </div>

  <div class="panel" id="panel-sheets">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:12px;flex-wrap:wrap">
      <div class="meta">Live view of <code>GET /api/sheet-rows</code> — exact 12-column Google Sheet order tracker format.</div>
      <div style="display:flex;gap:8px">
        <button type="button" class="btn" id="exportCsvBtn">Export CSV</button>
        <button type="button" class="btn" id="syncBtn2">Sync Sheet</button>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead id="sheetHead"></thead>
        <tbody id="sheetBody"></tbody>
      </table>
    </div>
  </div>

  <div class="panel" id="panel-workflow">
    <div class="pipeline">
      <div class="stage">
        <div class="stage-num">1</div>
        <h4>Customer Interaction</h4>
        <p>Customers order by text or voice note on <code>/</code> (or WhatsApp). Strictly grounded to Dot, human-like replies, auto-stops after "thank you" until New Chat, and silently mutes exploit/spam (&gt;5 continuous messages).</p>
        <div class="stage-stat" id="wfStage1">Guardrails active · max 5 continuous msgs</div>
      </div>
      <div class="stage">
        <div class="stage-num">2</div>
        <h4>Order Extraction Agent</h4>
        <p>Claude extracts structured items, quantities, customer name, and notes against today's menu. Python calculates prices and customer tier discounts deterministically.</p>
        <div class="stage-stat" id="wfStage2">Loading menu…</div>
      </div>
      <div class="stage">
        <div class="stage-num">3</div>
        <h4>Order Tracking in Sheets</h4>
        <p>Every confirmed slot order flows into <code>/api/sheet-rows</code>, <code>/api/summary</code>, and <code>/api/status</code> for real-time Google Sheet synchronization.</p>
        <div class="stage-stat" id="wfStage3">0 tracked rows</div>
      </div>
      <div class="stage">
        <div class="stage-num">4</div>
        <h4>Owner Notification &amp; Confirmation</h4>
        <p><code>/owner</code> polls <code>GET /api/orders</code> every 3s. Confirming or declining notifies the customer immediately and advances order lifecycle.</p>
        <div class="stage-stat" id="wfStage4">Polling live every 3s</div>
      </div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
let allOrders = [];
let sheetData = {columns: [], rows: []};
let activeFilter = 'all';
let busyOrders = new Set();

const toastEl = document.getElementById('toast');
function toast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.add('show');
  setTimeout(() => toastEl.classList.remove('show'), 2600);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function addFeed(text) {
  const feed = document.getElementById('feed');
  if (feed.children.length === 1 && feed.firstElementChild.classList.contains('meta')) {
    feed.innerHTML = '';
  }
  const item = document.createElement('div');
  item.className = 'feed-item';
  item.textContent = text;
  feed.prepend(item);
}

// Tabs
document.querySelectorAll('.tab').forEach(tab => {
  tab.onclick = () => {
    document.querySelectorAll('.tab').forEach(x => x.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(x => x.classList.remove('active'));
    tab.classList.add('active');
    document.getElementById('panel-' + tab.dataset.tab).classList.add('active');
  };
});

// Send owner action: uses POST /api/send with {"user":"owner","choice":"<action>:<id>"}
// For decline with a custom reason, uses POST /api/status so the reason is recorded and sent to the customer.
async function ownerChoice(orderId, choicePrefix, label) {
  busyOrders.add(orderId);
  renderOrders();
  try {
    const r = await fetch('/api/send', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({user: 'owner', choice: choicePrefix + ':' + orderId})
    });
    const data = await r.json().catch(() => ({}));
    if (data.ok === false) {
      toast('Action failed for #' + orderId);
    } else {
      toast('Order #' + orderId + ' · ' + label);
      addFeed('Sent: ' + label + ' for Order #' + orderId);
    }
  } catch (e) {
    toast('Network error updating #' + orderId);
  } finally {
    setTimeout(async () => {
      busyOrders.delete(orderId);
      await refreshAll();
    }, 900);
  }
}

async function declineWithReason(orderId) {
  const reason = prompt('Optional decline reason for Order #' + orderId + ' (leave blank to decline without a reason):');
  if (reason === null) return;
  if (!reason.trim()) {
    return ownerChoice(orderId, 'rejected', 'Declined');
  }
  busyOrders.add(orderId);
  renderOrders();
  try {
    const r = await fetch('/api/status', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({order_id: orderId, status: 'rejected', reason: reason.trim()})
    });
    const data = await r.json().catch(() => ({}));
    toast(data.result || ('Order #' + orderId + ' declined'));
    addFeed(data.result || ('Order #' + orderId + ' declined (' + reason.trim() + ')'));
  } catch (e) {
    toast('Network error declining #' + orderId);
  } finally {
    busyOrders.delete(orderId);
    await refreshAll();
  }
}

function renderFilters() {
  const counts = {all: allOrders.length, new: 0, accepted: 0, ready: 0, done: 0, rejected: 0, awaiting_slot: 0};
  for (const o of allOrders) counts[o.status] = (counts[o.status] || 0) + 1;
  const defs = [
    ['all', 'All'],
    ['new', 'Needs Action'],
    ['accepted', 'Accepted'],
    ['ready', 'Ready'],
    ['done', 'Completed'],
    ['rejected', 'Declined'],
    ['awaiting_slot', 'Awaiting Slot'],
  ];
  const el = document.getElementById('filters');
  el.innerHTML = defs.map(([k, lbl]) =>
    `<button type="button" class="chip ${activeFilter === k ? 'active' : ''}" data-f="${k}">${lbl} (${counts[k] || 0})</button>`
  ).join('');
  el.querySelectorAll('.chip').forEach(btn => {
    btn.onclick = () => { activeFilter = btn.dataset.f; renderFilters(); renderOrders(); };
  });
}

function renderOrders() {
  const list = document.getElementById('ordersList');
  const filtered = activeFilter === 'all' ? allOrders : allOrders.filter(o => o.status === activeFilter);
  if (!filtered.length) {
    list.innerHTML = '<div class="empty">No orders in this view yet. New customer orders appear automatically every 3 seconds.</div>';
    return;
  }
  list.innerHTML = filtered.map(o => {
    const status = o.status || 'new';
    const busy = busyOrders.has(o.id);
    const contact = String(o.phone || '').replace(/^web-/, '');
    const custName = o.customer_name ? esc(o.customer_name) + ' · ' : '';
    const created = (o.created_at || '').slice(0, 16).replace('T', ' ');
    const itemsHtml = (o.items || []).map(it =>
      `<div class="item-row"><span>${it.qty} × ${esc(it.name)}</span><span>£${Number(it.line_total).toFixed(2)}</span></div>`
    ).join('');
    const discHtml = Number(o.discount_pct || 0) > 0
      ? `<div class="item-row meta"><span>Discount (${esc(o.tier || '')}, ${o.discount_pct}% off)</span><span>−£${(Number(o.subtotal || 0) - Number(o.total || 0)).toFixed(2)}</span></div>`
      : '';
    const flagHtml = (o.tier === 'new' && Number(o.total) >= 150)
      ? `<div class="flag-box">Flag: large first order (£${Number(o.total).toFixed(2)})</div>` : '';
    const notesHtml = o.notes ? `<div class="note-box">Notes: ${esc(o.notes)}</div>` : '';
    const reasonHtml = o.reason ? `<div class="note-box">Reason: ${esc(o.reason)}</div>` : '';

    let actions = '';
    if (status === 'new') {
      actions = `
        <button type="button" class="btn confirm" ${busy ? 'disabled' : ''} onclick="ownerChoice(${o.id}, 'accepted', 'Confirmed')">Confirm</button>
        <button type="button" class="btn decline" ${busy ? 'disabled' : ''} onclick="declineWithReason(${o.id})">Decline</button>
      `;
    } else if (status === 'accepted') {
      actions = `
        <button type="button" class="btn primary" ${busy ? 'disabled' : ''} onclick="ownerChoice(${o.id}, 'ready', 'Marked Ready')">Mark Ready</button>
        <button type="button" class="btn decline" ${busy ? 'disabled' : ''} onclick="declineWithReason(${o.id})">Decline</button>
      `;
    } else if (status === 'ready') {
      actions = `
        <button type="button" class="btn primary" ${busy ? 'disabled' : ''} onclick="ownerChoice(${o.id}, 'done', 'Collected')">Mark Collected</button>
        <button type="button" class="btn decline" ${busy ? 'disabled' : ''} onclick="declineWithReason(${o.id})">Decline</button>
      `;
    } else if (status === 'awaiting_slot') {
      actions = `
        <span class="meta">Waiting for customer to pick a pickup time</span>
        <button type="button" class="btn decline" ${busy ? 'disabled' : ''} onclick="declineWithReason(${o.id})">Decline</button>
      `;
    }

    return `
      <div class="card ${status === 'new' ? 'needs-action' : ''}">
        <div class="card-head">
          <div>
            <span class="order-id">Order #${o.id}</span>
            <span class="meta"> · ${custName}${esc(contact)} · ${esc(created)}</span>
          </div>
          <div style="display:flex;gap:6px;align-items:center">
            ${o.slot ? `<span class="meta">Pickup ${esc(o.slot)}</span>` : ''}
            <span class="badge b-${esc(status)}">${esc(status.replace('_', ' '))}</span>
          </div>
        </div>
        <div class="items-box">
          ${itemsHtml}
          ${discHtml}
          <div class="total-row"><span>Total</span><span>£${Number(o.total || 0).toFixed(2)}</span></div>
        </div>
        ${flagHtml}
        ${notesHtml}
        ${reasonHtml}
        ${actions ? `<div class="card-actions">${actions}</div>` : ''}
      </div>
    `;
  }).join('');
}

function renderSheet() {
  const head = document.getElementById('sheetHead');
  const body = document.getElementById('sheetBody');
  const cols = sheetData.columns || [];
  const rows = sheetData.rows || [];
  head.innerHTML = '<tr>' + cols.map(c => `<th>${esc(c)}</th>`).join('') + '</tr>';
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="${cols.length || 1}" class="meta" style="text-align:center;padding:24px">No completed slot orders in sheet yet.</td></tr>`;
    return;
  }
  body.innerHTML = rows.map(r =>
    '<tr>' + cols.map(c => {
      const cls = (c === 'Items' || c === 'Notes') ? ' class="wrap-cell"' : '';
      return `<td${cls}>${esc(r[c])}</td>`;
    }).join('') + '</tr>'
  ).join('');
}

function updateKpis(summaryObj, menuItems) {
  const newCount = allOrders.filter(o => o.status === 'new').length;
  const openCount = (summaryObj && summaryObj.open) ? summaryObj.open.length
    : allOrders.filter(o => ['new', 'accepted', 'ready'].includes(o.status)).length;
  document.getElementById('kpiNew').textContent = newCount;
  document.getElementById('kpiOpen').textContent = openCount;

  const text = (summaryObj && summaryObj.summary) || '';
  const revMatch = text.match(/revenue\s*£([\d.]+)/i);
  const ordMatch = text.match(/Today:\s*(\d+)\s*orders/i);
  const bestMatch = text.match(/Best seller:\s*(.+)/i);
  document.getElementById('kpiRev').textContent = '£' + (revMatch ? revMatch[1] : '0.00');
  document.getElementById('kpiOrders').textContent = (ordMatch ? ordMatch[1] : '0') + ' orders today';
  document.getElementById('kpiBest').textContent = bestMatch ? bestMatch[1].trim() : '—';
  if (Array.isArray(menuItems)) {
    document.getElementById('kpiMenu').textContent = menuItems.length + ' items on menu';
    document.getElementById('wfStage2').textContent = menuItems.length + ' live menu items priced in Python';
  }
  document.getElementById('wfStage3').textContent = (sheetData.rows || []).length + ' order rows synced in tracker';
  document.getElementById('wfStage4').textContent = newCount + ' awaiting action · ' + openCount + ' open';
}

let cachedMenu = null;
async function refreshAll() {
  try {
    const [ordRes, sumRes, sheetRes, inboxRes] = await Promise.all([
      fetch('/api/orders'),
      fetch('/api/summary'),
      fetch('/api/sheet-rows'),
      fetch('/api/inbox?user=owner'),
    ]);
    if (ordRes.ok) allOrders = await ordRes.json();
    const sumObj = sumRes.ok ? await sumRes.json() : null;
    if (sheetRes.ok) sheetData = await sheetRes.json();
    if (inboxRes.ok) {
      const msgs = await inboxRes.json();
      for (const m of msgs) {
        if (m.text) addFeed(m.text);
      }
    }
    if (!cachedMenu) {
      const mRes = await fetch('/api/menu');
      if (mRes.ok) cachedMenu = await mRes.json();
    }
    renderFilters();
    renderOrders();
    renderSheet();
    updateKpis(sumObj, cachedMenu);
    const now = new Date();
    document.getElementById('pollLabel').textContent =
      'Live · 3s (' + now.toTimeString().slice(0, 8) + ')';
  } catch (e) {
    document.getElementById('pollLabel').textContent = 'Reconnecting…';
  }
}

document.getElementById('refreshBtn').onclick = refreshAll;

document.getElementById('cmdForm').onsubmit = async e => {
  e.preventDefault();
  const inp = document.getElementById('cmdInput');
  const v = inp.value.trim();
  if (!v) return;
  inp.value = '';
  addFeed('> ' + v);
  await fetch('/api/send', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({user: 'owner', text: v})
  });
  setTimeout(refreshAll, 900);
};

document.getElementById('menuFile').onchange = async e => {
  const f = e.target.files[0];
  if (!f) return;
  e.target.value = '';
  const r = await fetch('/api/menu?filename=' + encodeURIComponent(f.name), {method: 'POST', body: f});
  const data = await r.json().catch(() => ({}));
  cachedMenu = data.menu || null;
  toast('Menu loaded: ' + (data.summary || f.name));
  addFeed('Menu uploaded (' + f.name + '): ' + (data.summary || 'ok'));
  refreshAll();
};

async function triggerSync() {
  const r = await fetch('/api/sync', {method: 'POST'});
  const data = await r.json().catch(() => ({}));
  cachedMenu = data.menu || cachedMenu;
  toast('Sheet sync: ' + (data.summary || 'done'));
  addFeed('Sheet sync: ' + (data.summary || 'done'));
  refreshAll();
}
document.getElementById('syncBtn').onclick = triggerSync;
document.getElementById('syncBtn2').onclick = triggerSync;

document.getElementById('exportCsvBtn').onclick = () => {
  const cols = sheetData.columns || [];
  const rows = sheetData.rows || [];
  if (!cols.length) return;
  const csvCell = v => {
    let s = String(v ?? '');
    if (/^[\t\r ]*[=+\-@\t\r]/.test(s)) s = "'" + s;
    return '"' + s.replace(/"/g, '""') + '"';
  };
  const lines = [cols.map(csvCell).join(',')].concat(
    rows.map(r => cols.map(c => csvCell(r[c])).join(','))
  );
  const blob = new Blob([lines.join('\n')], {type: 'text/csv;charset=utf-8;'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'dot-orders.csv';
  a.click();
};

// Initial load + poll GET /api/orders every 3 seconds
refreshAll();
setInterval(refreshAll, 3000);
</script>
</body>
</html>"""


def page(owner: bool) -> str:
    return _OWNER_HTML if owner else _CUSTOMER_HTML
