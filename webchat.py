"""Web chat fallback for the demo (no WhatsApp needed). Served by app.py at / and /owner."""

_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { --bg:#f6f1ec; --card:#fff; --ink:#2b2420; --muted:#8a7f78; --accent:#c8536b; --me:#fbe3e8; --line:#e8dfd8; }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif; color:var(--ink); background:var(--bg);
         display:flex; justify-content:center; height:100dvh; }
  .phone { width:100%; max-width:440px; display:flex; flex-direction:column; background:var(--card);
           border-left:1px solid var(--line); border-right:1px solid var(--line); }
  header { padding:14px 16px; border-bottom:1px solid var(--line); display:flex; gap:10px; align-items:center; }
  .avatar { width:36px; height:36px; border-radius:50%; background:var(--accent); color:#fff; display:grid; place-items:center; font-size:18px; }
  header b { display:block; } header small { color:var(--muted); }
  #log { flex:1; overflow-y:auto; padding:16px; display:flex; flex-direction:column; gap:8px; background:var(--bg); }
  .msg { max-width:82%; padding:9px 12px; border-radius:14px; white-space:pre-wrap; word-wrap:break-word; }
  .bot { align-self:flex-start; background:var(--card); border:1px solid var(--line); border-bottom-left-radius:4px; }
  .me  { align-self:flex-end; background:var(--me); border-bottom-right-radius:4px; }
  .note { align-self:center; color:var(--muted); font-size:13px; font-style:italic; }
  .choices { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
  .choices button { border:1px solid var(--accent); color:var(--accent); background:#fff; border-radius:999px;
                    padding:5px 12px; font:inherit; font-size:14px; cursor:pointer; }
  .choices button:hover:not(:disabled) { background:var(--accent); color:#fff; }
  .choices button:disabled { opacity:.45; cursor:default; }
  form { display:flex; gap:8px; padding:10px; border-top:1px solid var(--line); }
  input { flex:1; border:1px solid var(--line); border-radius:999px; padding:10px 14px; font:inherit; outline:none; }
  input:focus { border-color:var(--accent); }
  .round { width:42px; height:42px; border-radius:50%; border:0; background:var(--accent); color:#fff; font-size:18px; cursor:pointer; }
  .round.rec { background:#2b2420; animation:pulse 1s infinite; }
  @keyframes pulse { 50% { opacity:.6; } }
  .typing { color:var(--muted); font-size:13px; padding:0 16px 6px; min-height:20px; background:var(--bg); }
</style>
</head>
<body>
<div class="phone">
  <header><div class="avatar">__ICON__</div><div><b>__TITLE__</b><small id="who">__SUB__</small></div></header>
  <div id="log"></div>
  <div class="typing" id="typing"></div>
  <form id="f">
    <input id="t" autocomplete="off" placeholder="__PLACEHOLDER__">
    __MIC__
    <button class="round" title="Send">➤</button>
  </form>
</div>
<script>
const OWNER = __OWNER__;
const log = document.getElementById('log'), t = document.getElementById('t'), typing = document.getElementById('typing');
let user = OWNER ? 'owner' : localStorage.getItem('shopagent_phone');
let waitTimer = null;

function add(cls, text, choices) {
  const d = document.createElement('div'); d.className = 'msg ' + cls; d.textContent = text;
  if (choices && choices.length) {
    const c = document.createElement('div'); c.className = 'choices';
    for (const ch of choices) {
      const b = document.createElement('button'); b.textContent = ch.title;
      b.onclick = () => { c.querySelectorAll('button').forEach(x => x.disabled = true); add('me', ch.title); post({choice: ch.id}); };
      c.appendChild(b);
    }
    d.appendChild(c);
  }
  log.appendChild(d); log.scrollTop = log.scrollHeight;
}
function waiting(on) {
  clearTimeout(waitTimer);
  typing.textContent = on ? (OWNER ? 'working…' : 'shop is typing…') : '';
  if (on) waitTimer = setTimeout(() => typing.textContent = '', 30000);
}
async function post(body) {
  waiting(true);
  await fetch('/api/send', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({user, ...body})});
}
async function poll() {
  try {
    const r = await fetch('/api/inbox?user=' + encodeURIComponent(user));
    for (const m of await r.json()) {
      if (m.transcript !== undefined) { add('note', '🎙️ heard: “' + m.transcript + '”'); continue; }
      waiting(false); add('bot', m.text, m.choices);
    }
  } catch (e) {}
  setTimeout(poll, 1200);
}
document.getElementById('f').onsubmit = e => {
  e.preventDefault(); const v = t.value.trim(); if (!v) return; t.value = '';
  if (!user) {
    user = v; localStorage.setItem('shopagent_phone', v);
    t.placeholder = 'Type your order…'; document.getElementById('who').textContent = 'you: ' + v;
    add('bot', 'Thanks! What would you like today? 🌷 You can type or send a voice note.'); poll(); return;
  }
  add('me', v); post({text: v});
};

// Voice notes: click to record, click again to send
let rec = null, chunks = [];
const mic = document.getElementById('mic');
if (mic) mic.onclick = async () => {
  if (!user) { add('bot', 'Please type your phone number first 🙂'); return; }
  if (rec && rec.state === 'recording') { rec.stop(); return; }
  const stream = await navigator.mediaDevices.getUserMedia({audio: true});
  rec = new MediaRecorder(stream); chunks = [];
  rec.ondataavailable = e => chunks.push(e.data);
  rec.onstop = async () => {
    stream.getTracks().forEach(x => x.stop()); mic.classList.remove('rec'); mic.textContent = '🎙️';
    const blob = new Blob(chunks, {type: rec.mimeType});
    add('me', '🎙️ voice note'); waiting(true);
    await fetch('/api/voice?user=' + encodeURIComponent(user), {method:'POST', body: blob});
  };
  rec.start(); mic.classList.add('rec'); mic.textContent = '■';
};

// Owner: upload today's menu / offers (Excel or CSV)
const file = document.getElementById('file');
if (file) file.onchange = async () => {
  const f = file.files[0]; if (!f) return; file.value = '';
  add('me', '📄 ' + f.name);
  const r = await (await fetch('/api/menu?filename=' + encodeURIComponent(f.name), {method:'POST', body: f})).json();
  add('bot', '✅ Loaded: ' + r.summary + '\n\nToday: ' + r.menu.map(m => m.name + ' £' + m.price).join(', '));
};

if (OWNER) { add('note', 'New orders appear here with Confirm / Decline. 📄 = upload today\'s menu (Excel/CSV).'); poll(); }
else if (user) { document.getElementById('who').textContent = 'you: ' + user; t.placeholder = 'Type your order…'; poll(); }
else { add('bot', 'Hi! 🌸 Welcome to Petal & Stem. Please type your phone number so we can recognise you.'); }
</script>
</body>
</html>"""


def page(owner: bool) -> str:
    mic = ('<label class="round" id="up" title="Upload menu (Excel/CSV)" style="display:grid;place-items:center">📄'
           '<input type="file" id="file" accept=".xlsx,.csv" hidden></label>') if owner else \
          '<button type="button" class="round" id="mic" title="Voice note">🎙️</button>'
    return (_HTML
            .replace("__TITLE__", "Petal & Stem · Owner" if owner else "Petal & Stem")
            .replace("__ICON__", "🧾" if owner else "💐")
            .replace("__SUB__", "orders inbox" if owner else "florist · click & collect")
            .replace("__PLACEHOLDER__", "Orders arrive here" if owner else "Your phone number…")
            .replace("__MIC__", mic)
            .replace("__OWNER__", "true" if owner else "false"))
