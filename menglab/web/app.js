"use strict";

const GPU_LABEL = { "4090": "RTX 4090", "5090": "RTX 5090", "3090Ti": "RTX 3090 Ti", "3080Ti": "RTX 3080 Ti", "A6000": "RTX A6000" };
const COLORS = ["#62a0ea", "#57e389", "#f8e45c", "#ff7b63", "#dc8add", "#5bc8af", "#ffbe6f", "#99c1f1", "#c0bfbc"];
const $ = (s) => document.querySelector(s);

// ---------------- 通信 ----------------
let TOKEN = "";
const START_VIEW = (location.hash.match(/view=(\w+)/) || [])[1];
(function takeToken() {
  const m = location.hash.match(/t=([\w-]+)/);
  if (m) { sessionStorage.setItem("t", m[1]); history.replaceState(null, "", location.pathname); }
  TOKEN = sessionStorage.getItem("t") || "";
})();

async function api(method, path, body) {
  const r = await fetch(path, {
    method, headers: { "X-Token": TOKEN, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  let d = {};
  try { d = await r.json(); } catch (e) { /* 空 */ }
  if (!r.ok) {
    if (r.status === 401) { S.state && (S.state.need_login = true); render(); }
    throw new Error(d.error || `HTTP ${r.status}`);
  }
  return d;
}

// ---------------- 状態 ----------------
const S = {
  state: null, rows: new Map(), order: "", prevStatus: {},
  filter: localStorage.getItem("filter") || "all",
  sort: localStorage.getItem("sort") || "0",
  types: new Set(JSON.parse(localStorage.getItem("types") || "[]")),
  query: "",
};

const gtype = (name) => (name || "?").split("-")[0];
const detailOf = (r) => (S.state.details || {})[String(r.id)] || {};
const isIdle = (r) => r.status === "occupied" && r.gpus.length > 0 && r.gpus.every((g) => (g.utilization || 0) < 1 && (g.memory_used || 0) < 500);
const kindOf = (r) => (r.status === "ready" ? "ready" : isIdle(r) ? "idle" : r.status === "occupied" ? "occupied" : "other");
const isMine = (r) => !!(S.state.mine && S.state.mine.using && r.name && S.state.mine.using.includes(r.name));

function parseUntil(s) {
  const m = (s || "").match(/^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)/);
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null;
}
function remain(s) {
  const t = parseUntil(s); if (!t) return "";
  const sec = (t - Date.now()) / 1000; if (sec <= 0) return "期限切れ";
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  return d ? `あと ${d}日 ${h}時間` : h ? `あと ${h}時間 ${m}分` : `あと ${m}分`;
}
function shortUntil(s) {
  const t = parseUntil(s); if (!t) return "";
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((new Date(t).setHours(0, 0, 0, 0) - today) / 86400000);
  const day = days === 0 ? "今日" : days === 1 ? "明日" : `${t.getMonth() + 1}/${t.getDate()}`;
  return `${day} ${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
}
const fmtH = (h) => (h >= 100 ? `${h.toFixed(0)} h` : `${h.toFixed(1)} h`);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---------------- 取得 ----------------
async function poll() {
  try {
    const st = await api("GET", "/api/state");
    notifyChanges(st);
    S.state = st;
    render();
  } catch (e) {
    $("#sub").textContent = `アプリに接続できません（終了した可能性があります）: ${e.message}`;
  }
}

function notifyChanges(st) {
  const watch = new Set(st.watch || []);
  for (const r of st.servers || []) {
    const before = S.prevStatus[r.name];
    if (before && before !== "ready" && r.status === "ready" && watch.has(r.name)) {
      toast(`${r.name} が空きました`, 8000);
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(`${r.name} が空きました`, { body: `${r.ip || ""} — 研究室 GPU から予約できます` });
      }
    }
    S.prevStatus[r.name] = r.status;
  }
}

// ---------------- 描画 ----------------
function render() {
  const st = S.state;
  if (!TOKEN) { $("#notoken").hidden = false; $("#main").hidden = true; return; }
  if (!st) return;
  $("#btn-account").textContent = st.user || "ログイン";
  $("#btn-refresh").hidden = $("#btn-stats").hidden = !!st.need_login;
  if (st.need_login) {
    $("#login").hidden = false; $("#main").hidden = true;
    $("#sub").textContent = "ログインしてください";
    if (st.error) $("#login-err").textContent = st.error;
    return;
  }
  $("#login").hidden = true; $("#main").hidden = false;
  const srv = st.servers || [];
  const t = st.last_ok ? new Date(st.last_ok * 1000) : null;
  let sub = st.loading && !t ? "読み込み中…" : t ? `${t.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" })} 更新` : "";
  if (!st.last_detail && t) sub += " · 予約者を読み込み中";
  if (st.error) sub += ` · ${st.error}`;
  $("#sub").textContent = sub;
  $("#sub").className = st.error ? "down" : "dim";

  renderHero(srv); renderMine(); renderFilters(srv);
  const rows = srv.filter(match);
  const sorters = [
    (r) => [{ ready: 0, idle: 1, occupied: 2 }[kindOf(r)] ?? 3, r.name],
    (r) => [0, r.name],
    (r) => [r.status === "ready" ? 0 : 1, (parseUntil(detailOf(r).until) || new Date(8.64e15)).getTime(), r.name],
    (r) => [-Math.max(0, ...r.gpus.map((g) => g.utilization || 0)), r.name],
  ];
  const key = sorters[+S.sort] || sorters[0];
  rows.sort((a, b) => { const x = key(a), y = key(b); return x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : String(x[2] || "").localeCompare(String(y[2] || "")); });

  const box = $("#rows");
  for (const r of rows) {
    let row = S.rows.get(r.name);
    if (!row || row.ngpu !== r.gpus.length) { row = makeRow(r); S.rows.set(r.name, row); }
    updateRow(row, r);
  }
  const order = rows.map((r) => r.name).join("\n");
  if (order !== S.order) { box.replaceChildren(...rows.map((r) => S.rows.get(r.name).el)); S.order = order; }
  $("#empty").hidden = rows.length > 0;
}

function renderHero(srv) {
  const n = { ready: 0, idle: 0, occupied: 0 };
  srv.forEach((r) => { const k = kindOf(r); if (k in n) n[k]++; });
  const gfree = srv.filter((r) => r.status === "ready").reduce((a, r) => a + r.gpus.length, 0);
  $("#h-free").textContent = n.ready; $("#h-free-l").textContent = `空き · GPU ${gfree} 枚`;
  $("#h-idle").textContent = n.idle; $("#h-busy").textContent = n.occupied;
  let nxt = null;
  for (const r of srv) {
    const u = parseUntil(detailOf(r).until);
    if (r.status === "occupied" && u && (!nxt || u < nxt[0])) nxt = [u, r];
  }
  if (nxt) {
    const s = detailOf(nxt[1]).until;
    $("#h-next").textContent = nxt[1].name; $("#h-next-l").textContent = `次に空く · ${shortUntil(s)}（${remain(s)}）`;
  } else { $("#h-next").textContent = "—"; $("#h-next-l").textContent = S.state.last_detail ? "次に空く · なし" : "次に空く · 読み込み中"; }
}

const ACT_NAMES = {
  release: ["利用終了", "danger", "この予約を終了しますか？", "サーバーは空きに戻り、ほかの人が予約できるようになります。取り消せません。"],
  renew: ["48時間延長", "primary", "予約を 48 時間延長しますか？", "残りが 48 時間を切っているときだけ延長できます。"],
  cancel_queue: ["順番待ちを取消", "quiet", "順番待ちを取り消しますか？", "順番は失われます。"],
};

let mineSig = "";
function renderMine() {
  const m = S.state.mine, box = $("#mine");
  const sig = JSON.stringify(m || null);
  if (sig === mineSig) return;
  mineSig = sig;
  box.replaceChildren();
  if (!m) { box.hidden = true; return; }
  if (m.error) { box.hidden = false; box.append(el("div", "dim", `自分の予約を読めませんでした: ${m.error}`)); return; }
  const nothing = (m.using || "").includes("No active") && (m.queue || "").includes("Not in any") && !(m.actions || []).length;
  if (nothing) { box.hidden = true; return; }
  box.hidden = false;
  const txt = el("div", "txt");
  txt.append(el("div", "colhead", "自分の予約"), el("div", "", `使用中  ${m.using || ""}`), el("div", "", `順番待ち  ${m.queue || ""}`));
  const bb = el("div", "acts");
  (m.actions || []).forEach((a, i) => {
    const [label, cls, q, body] = ACT_NAMES[a.kind];
    const b = el("button", `act ${cls}`, label); b.title = a.context;
    b.onclick = () => confirmDo(q, `${body}\n（対象: …${a.context.slice(-60)}）`, label, cls === "danger",
      () => api("POST", "/api/act", { index: i, kind: a.kind }));
    bb.append(b);
  });
  box.append(txt, bb);
}

const FILTERS = [["all", "すべて"], ["free", "空き"], ["idle", "動いていない"], ["busy", "使用中"], ["watch", "見張り中"]];
let typesSig = "";
function renderFilters(srv) {
  const f = $("#filters");
  if (!f.childElementCount) {
    for (const [k, t] of FILTERS) {
      const b = el("button", "", t); b.dataset.k = k;
      b.onclick = () => { S.filter = k; localStorage.setItem("filter", k); render(); };
      f.append(b);
    }
  }
  for (const b of f.children) b.classList.toggle("on", b.dataset.k === S.filter);
  const types = [...new Set(srv.map((r) => gtype(r.name)))].sort();
  const sig = JSON.stringify(types.map((t) => [t, srv.filter((r) => gtype(r.name) === t && r.status === "ready").length]));
  const tb = $("#types");
  if (sig !== typesSig) {
    typesSig = sig; tb.replaceChildren();
    for (const t of types) {
      const all = srv.filter((r) => gtype(r.name) === t), free = all.filter((r) => r.status === "ready").length;
      const b = el("button", "", `${t}  ${free}/${all.length}`); b.dataset.t = t;
      b.title = `${GPU_LABEL[t] || t}: 空き ${free} / ${all.length} 台（複数選べます）`;
      b.onclick = () => { S.types.has(t) ? S.types.delete(t) : S.types.add(t); localStorage.setItem("types", JSON.stringify([...S.types])); render(); };
      tb.append(b);
    }
  }
  for (const b of tb.children) b.classList.toggle("on", S.types.has(b.dataset.t));
}

function match(r) {
  const k = kindOf(r);
  if (S.filter === "free" && k !== "ready") return false;
  if (S.filter === "idle" && k !== "idle") return false;
  if (S.filter === "busy" && k !== "occupied") return false;
  if (S.filter === "watch" && !(S.state.watch || []).includes(r.name)) return false;
  if (S.types.size && !S.types.has(gtype(r.name))) return false;
  if (S.query) {
    const d = detailOf(r);
    const hay = [r.name, r.ip, d.user, ...(d.queue || [])].join(" ").toLowerCase();
    if (!hay.includes(S.query)) return false;
  }
  return true;
}

// ---------------- 行 ----------------
function makeRow(r) {
  const row = { el: el("div", "row"), ngpu: r.gpus.length, r };
  const dot = el("div"); row.dot = el("div", "dot"); dot.append(row.dot);
  const srvc = el("div"); row.name = el("div", "name ell"); row.gt = el("div", "gtype ell"); srvc.append(row.name, row.gt);
  const who = el("div"); row.who = el("div", "who ell"); row.when = el("div", "when ell"); who.append(row.who, row.when);
  const util = el("div", "bars"); row.bars = r.gpus.map(() => {
    const b = el("div", "bar"), tr = el("div", "track"), fi = el("div", "fill"), n = el("div", "num");
    tr.append(fi); b.append(tr, n); util.append(b); return { fi, n };
  });
  row.mem = el("div", "num c-mem"); row.temp = el("div", "num c-temp");
  const acts = el("div", "acts");
  row.bRes = el("button", "act primary", "予約"); row.bRes.onclick = () => askReserve(row.r);
  row.bQ = el("button", "act quiet", "順番待ち");
  row.bQ.onclick = () => confirmDo(`${row.r.name} の順番待ちに入りますか？`, "前の人の予約が終わると、順番に使えるようになります。", "順番待ちに入る", false,
    () => api("POST", "/api/queue", { id: row.r.id }));
  row.bT = el("button", "icon mono", ">_"); row.bT.title = "端末で接続 (ssh)"; row.bT.onclick = () => openTerminal(row.r);
  row.bW = el("button", "icon"); row.bW.append(el("span", "emoji", "🔔")); row.bW.onclick = () => toggleWatch(row.r);
  const bm = el("button", "icon", "⋯"); bm.title = "その他"; bm.onclick = (e) => showMenu(e, row.r);
  acts.append(row.bRes, row.bQ, row.bT, row.bW, bm);
  row.el.append(dot, srvc, who, util, row.mem, row.temp, acts);
  return row;
}

function updateRow(row, r) {
  row.r = r;
  const k = kindOf(r), d = detailOf(r), ng = r.gpus.length;
  row.dot.className = `dot ${k}`;
  row.dot.title = { ready: "空き", idle: "予約中だが動いていない", occupied: "使用中" }[k] || r.status;
  row.name.textContent = r.name; row.name.title = r.ip || "";
  row.gt.textContent = `${GPU_LABEL[gtype(r.name)] || gtype(r.name)}${ng > 1 ? "  ×" + ng : ""}`;
  if (r.status === "ready") {
    row.who.textContent = "空き"; row.who.className = "who ell up"; row.when.textContent = d.queue && d.queue.length ? `待ち: ${d.queue[0]}` : "";
    row.when.className = "when ell";
  } else {
    row.who.textContent = (d.user || (S.state.last_detail ? "—" : "…")) + (isMine(r) ? "（自分）" : "");
    row.who.className = `who ell${isMine(r) ? " accent" : ""}`;
    const rem = remain(d.until);
    row.when.textContent = d.until ? `${shortUntil(d.until)} まで（${rem}）` + (d.queue && d.queue.length ? ` · 待ち ${d.queue.length}` : "") : "";
    const left = parseUntil(d.until); row.when.className = `when ell${left && left - Date.now() < 6 * 3600e3 ? " soon" : ""}`;
  }
  row.who.title = row.who.textContent + (d.queue && d.queue.length ? `\n待ち: ${d.queue.join(", ")}` : "");
  r.gpus.forEach((g, i) => {
    const u = Math.round(g.utilization || 0), b = row.bars[i];
    b.fi.style.width = `${Math.min(100, u)}%`;
    b.fi.className = `fill${u >= 80 ? " hi" : u >= 30 ? " mid" : ""}`;
    b.n.textContent = `${u}%`;
  });
  const used = r.gpus.reduce((a, g) => a + (g.memory_used || 0), 0) / 1024, tot = r.gpus.reduce((a, g) => a + (g.memory_total || 0), 0) / 1024;
  row.mem.textContent = tot ? `${used.toFixed(0)} / ${tot.toFixed(0)} GB` : "—";
  const temp = Math.max(0, ...r.gpus.map((g) => g.temperature || 0));
  row.temp.textContent = temp ? `${temp.toFixed(0)}°C` : "—";
  row.temp.className = `num c-temp${temp >= 80 ? " down" : ""}`;
  row.bRes.disabled = r.status !== "ready";
  row.bQ.disabled = r.status !== "occupied" || isMine(r);
  const watching = (S.state.watch || []).includes(r.name);
  row.bW.classList.toggle("on", watching);
  row.bW.title = watching ? "見張りをやめる" : "空いたら知らせる";
}

// ---------------- 操作 ----------------
let menuEl = null;
function closeMenu() { if (menuEl) { menuEl.remove(); menuEl = null; } }
document.addEventListener("click", (e) => { if (menuEl && !menuEl.contains(e.target)) closeMenu(); }, true);

function showMenu(ev, r) {
  ev.stopPropagation(); closeMenu();
  const m = el("div", "menu");
  const items = [
    ["端末で接続", () => openTerminal(r)],
    ["SSH アカウント…", () => accountDialog(r)],
    ["接続先を設定…", () => connDialog(r)],
    ["IP をコピー", () => copy(r.ip || "", "IP をコピーしました")],
    ["サイトの詳細ページを開く", () => window.open(`${S.state.site}index.php/server_details/?id=${r.id}&gpu=0`, "_blank", "noopener")],
  ];
  for (const [t, fn] of items) { const b = el("button", "", t); b.onclick = () => { closeMenu(); fn(); }; m.append(b); }
  document.body.append(m);
  const rc = ev.currentTarget.getBoundingClientRect();
  m.style.top = `${rc.bottom + window.scrollY + 4}px`;
  m.style.left = `${Math.max(8, rc.right + window.scrollX - m.offsetWidth)}px`;
  menuEl = m;
}

function toast(msg, ms = 4000) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), ms);
}

async function copy(text, msg) {
  try { await navigator.clipboard.writeText(text); toast(msg || "コピーしました"); }
  catch (e) { toast("コピーできませんでした"); }
}

// 汎用のダイアログ。buttons: [[label, cls, fn(返り値 false なら閉じない)]]
function dialog(title, body, buttons) {
  const d = $("#dlg");
  $("#dlg-title").textContent = title;
  const b = $("#dlg-body"); b.replaceChildren();
  if (typeof body === "string") { const p = el("p", "", body); p.style.whiteSpace = "pre-wrap"; b.append(p); } else if (body) b.append(body);
  $("#dlg-err").textContent = "";
  const bb = $("#dlg-buttons"); bb.replaceChildren();
  for (const [label, cls, fn] of buttons) {
    const btn = el("button", `act ${cls || ""}`, label); btn.type = "button";
    btn.onclick = async () => {
      if (!fn) { d.close(); return; }
      bb.querySelectorAll("button").forEach((x) => (x.disabled = true));
      try { const keep = await fn(); if (keep !== false) d.close(); }
      catch (e) { $("#dlg-err").textContent = e.message; }
      finally { bb.querySelectorAll("button").forEach((x) => (x.disabled = false)); }
    };
    bb.append(btn);
  }
  if (!d.open) d.showModal();
}

function confirmDo(title, body, okLabel, danger, fn) {
  dialog(title, body, [["やめる", "quiet"], [okLabel, danger ? "danger" : "primary", async () => {
    await fn(); toast("完了しました"); setTimeout(poll, 1500);
  }]]);
}

function askReserve(r) {
  const box = el("div");
  const ng = r.gpus.length;
  box.append(el("p", "dim", `${GPU_LABEL[gtype(r.name)] || ""}${ng > 1 ? " ×" + ng : ""} · ${r.ip || ""}\n予約者はログイン中のアカウント（${S.state.user}）です。`));
  box.firstChild.style.whiteSpace = "pre-wrap";
  const lab1 = el("label", "", "終了日（最長 6 日後まで）"), sel = document.createElement("select");
  const wd = "日月火水木金土";
  for (let i = 0; i <= 6; i++) {
    const t = new Date(); t.setDate(t.getDate() + i);
    const iso = `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
    const o = el("option", "", `${iso}（${wd[t.getDay()]}）${i === 0 ? " 今日" : ""}`); o.value = iso; sel.append(o);
  }
  sel.selectedIndex = 2; lab1.append(sel);
  const lab2 = el("label", "", "終了時刻（任意）"), tm = document.createElement("input"); tm.type = "time"; lab2.append(tm);
  box.append(lab1, lab2);
  dialog(`${r.name} を予約`, box, [["やめる", "quiet"], ["予約する", "primary", async () => {
    const out = await api("POST", "/api/reserve", { id: r.id, date: sel.value, time: tm.value });
    const a = out.after || {};
    toast(a.user ? `予約しました（${a.user}、${a.until} まで）` : "送信しました。反映まで少し待ってください", 6000);
    setTimeout(poll, 1500);
  }]]);
}

async function toggleWatch(r) {
  const on = !(S.state.watch || []).includes(r.name);
  if (on && "Notification" in window && Notification.permission === "default") {
    try { await Notification.requestPermission(); } catch (e) { /* 通知なしでも続ける */ }
  }
  const out = await api("POST", "/api/watch", { name: r.name, on });
  S.state.watch = out.watch; render();
  toast(on ? `${r.name} が空いたら知らせます（このアプリを開いている間）` : `${r.name} の見張りをやめました`);
}

async function openTerminal(r) {
  toast(`${r.name} に接続しています…`);
  try {
    const out = await api("POST", "/api/terminal", { id: r.id, ip: r.ip });
    if (out.opened) toast(`端末を開きました: ${out.command}`, 6000);
    else commandDialog(`${r.name} に接続`, out.message, out.command);
  } catch (e) {
    dialog(`${r.name} に接続できません`, e.message, [["閉じる", "quiet"], ["SSH アカウント…", "primary", () => { accountDialog(r); return false; }]]);
  }
}

function commandDialog(title, msg, cmd) {
  const box = el("div");
  if (msg) box.append(el("p", "dim", msg));
  box.append(el("div", "cmd mono", cmd));
  dialog(title, box, [["閉じる", "quiet"], ["コマンドをコピー", "primary", () => copy(cmd)]]);
}

function kvRow(grid, k, v, secret) {
  grid.append(el("div", "k", k));
  const val = el("div", "mono", secret ? "••••••••••••" : String(v));
  grid.append(val);
  const btns = el("div", "acts");
  if (secret) {
    const s = el("button", "act quiet", "表示"); s.type = "button";
    s.onclick = () => { const shown = val.textContent === v; val.textContent = shown ? "••••••••••••" : v; s.textContent = shown ? "表示" : "隠す"; };
    btns.append(s);
  }
  const c = el("button", "act quiet", "コピー"); c.type = "button"; c.onclick = () => copy(String(v), `${k}をコピーしました`);
  btns.append(c); grid.append(btns);
}

async function accountDialog(r) {
  dialog(`${r.name} の SSH アカウント`, "読み込み中…", [["閉じる", "quiet"]]);
  let info;
  try { info = await api("GET", `/api/account?id=${r.id}`); }
  catch (e) { $("#dlg-err").textContent = e.message; return; }
  showAccount(r, info);
}

function showAccount(r, info) {
  const title = `${r.name} の SSH アカウント`;
  if (!info.has_account) {
    return dialog(title, "このサーバーにはまだ自分のアカウントがありません。サイトの「SSH アカウント作成」と同じ操作で作れます。",
      [["閉じる", "quiet"], ["作成する", "primary", async () => { showAccount(r, await api("POST", "/api/account/create", { id: r.id })); return false; }]]);
  }
  if (info.syncing) {
    return dialog(title, "作成の途中で止まっています。続きを実行して完了させます。",
      [["閉じる", "quiet"], ["完了させる", "primary", async () => { const o = await api("POST", "/api/account/sync", { id: r.id }); showAccount(r, o.info); return false; }]]);
  }
  const box = el("div"), grid = el("div", "kv");
  if (info.user) kvRow(grid, "ユーザー名", info.user);
  if (info.host) kvRow(grid, "ホスト", info.host);
  kvRow(grid, "ポート", info.port || 22);
  if (info.initial_password) kvRow(grid, "初期パスワード", info.initial_password, true);
  box.append(grid);
  if (info.initial_password) box.append(el("p", "dim", "初回ログイン後に passwd でパスワードを変えてください。"));
  else box.append(el("p", "dim", "初期パスワードはサイトに表示されなくなっています。"));
  dialog(title, box, [["閉じる", "quiet"], ["この内容を接続先に保存", "primary", async () => {
    await api("POST", "/api/conn", { id: r.id, user: info.user, host: info.host || r.ip, port: info.port || 22 });
    toast("接続先を保存しました");
  }]]);
}

async function connDialog(r) {
  let c = null;
  try { c = (await api("GET", `/api/conn?id=${r.id}`)).conn; } catch (e) { /* 未保存 */ }
  c = c || { user: S.state.user || "", host: r.ip || "", port: 22 };
  const box = el("div");
  box.append(el("p", "dim", "空欄のままにすると、サイトの SSH アカウントの情報を使います。"));
  const inputs = {};
  for (const [k, label] of [["user", "ユーザー名"], ["host", "ホスト"], ["port", "ポート"]]) {
    const l = el("label", "", label), i = document.createElement("input"); i.value = c[k]; inputs[k] = i; l.append(i); box.append(l);
  }
  inputs.port.type = "number";
  dialog(`${r.name} の接続先`, box, [["やめる", "quiet"], ["保存", "primary", async () => {
    const o = await api("POST", "/api/conn", { id: r.id, user: inputs.user.value, host: inputs.host.value, port: inputs.port.value });
    toast(`保存しました: ${o.command}`);
  }]]);
}

function accountMenu() {
  const st = S.state || {};
  if (!st.user) return;
  dialog("ログイン情報", `${st.user} でログインしています。\nサイト: ${st.site}`, [
    ["閉じる", "quiet"],
    ["ログアウト", "danger", async () => { await api("POST", "/api/logout"); mineSig = ""; await poll(); }],
  ]);
}

// ---------------- 利用状況 ----------------
const PERIODS = [["24 時間", 86400], ["7 日", 7 * 86400], ["30 日", 30 * 86400], ["すべて", 0]];
const METRICS = [["reserved", "予約した GPU 時間"], ["used", "実際に使った GPU 時間"], ["idle", "予約して使っていない時間"]];
const ST = { period: 1, metric: "reserved", data: null };

function openStats() {
  const d = $("#stats");
  const tabs = (box, items, cur, set) => {
    box.replaceChildren();
    items.forEach(([k, t], i) => {
      const b = el("button", "", t); const key = typeof k === "number" ? i : k;
      b.classList.toggle("on", key === cur); b.onclick = () => set(key); box.append(b);
    });
  };
  const draw = () => {
    tabs($("#st-period"), PERIODS.map(([t], i) => [i, t]), ST.period, (i) => { ST.period = i; load(); });
    tabs($("#st-metric"), METRICS, ST.metric, (k) => { ST.metric = k; draw(); });
    renderStats();
  };
  const load = async () => {
    $("#st-sub").textContent = "読み込み中…"; draw();
    const span = PERIODS[ST.period][1];
    const q = span ? `?since=${Math.floor(Date.now() / 1000 - span)}` : "";
    try { ST.data = await api("GET", `/api/stats${q}`); } catch (e) { $("#st-sub").textContent = e.message; return; }
    draw();
  };
  ST.redraw = draw;
  if (!d.open) d.showModal();
  load();
}

function statValues() {
  const d = ST.data; let v = {};
  if (ST.metric === "reserved") { v = { ...d.est_reserved }; for (const [k, x] of Object.entries(d.reserved)) v[k] = (v[k] || 0) + x; }
  else v = { ...d[ST.metric] };
  return Object.entries(v).filter(([, x]) => x > 0.01).sort((a, b) => b[1] - a[1]);
}

function renderStats() {
  const d = ST.data;
  if (!d) return;
  const first = d.first ? new Date(d.first * 1000) : null;
  $("#st-sub").textContent = `記録 ${d.n_samples} 回` + (first ? `（${first.getMonth() + 1}/${first.getDate()} ${first.toTimeString().slice(0, 5)} から）` : "");
  const vals = statValues(), tot = vals.reduce((a, [, x]) => a + x, 0) || 1;
  const resTot = Object.values(d.reserved).reduce((a, x) => a + x, 0);
  $("#st-total").textContent = ST.metric === "idle" && resTot ? `合計 ${fmtH(tot)}（記録中の予約 ${fmtH(resTot)} の ${(tot / resTot * 100).toFixed(0)}%）`
    : `合計 ${fmtH(tot)}（GPU 1 枚 × 1 時間 = 1 h）`;
  drawPie(vals);
  const rank = $("#rank"); rank.replaceChildren();
  if (!vals.length) rank.append(el("div", "dim", "この期間の記録はまだありません。"));
  const mx = vals.length ? vals[0][1] : 1;
  vals.slice(0, 20).forEach(([k, x], i) => {
    const row = el("div", "rk");
    row.append(el("div", `n${i < 3 ? " r" + (i + 1) : ""}`, i + 1), el("div", "ell", k));
    const tr = el("div", "track"), fi = el("div", "fill"); fi.style.width = `${x / mx * 100}%`; fi.style.background = COLORS[Math.min(i, 8)]; tr.append(fi);
    let pct = `${(x / tot * 100).toFixed(1)}%`;
    if (ST.metric === "idle") { const r = d.reserved[k] || 0; pct = r ? `予約の ${(x / r * 100).toFixed(0)}%` : "—"; }
    row.append(tr, el("div", "num", fmtH(x)), el("div", "pct", pct));
    rank.append(row);
  });
  $("#st-note").textContent = {
    reserved: "予約した GPU 時間 = 予約中だった時間 × そのサーバーの GPU 数（名前はサイトの表示名）。記録を始める前の分は、サイトの予約履歴（各サーバー直近 10 件、終了時刻のみ）から推定しています（1 つ前の予約の終了から、その予約の終了まで。最長 6 日）。早めに終了した予約は長めに数えられます。",
    used: "実際に使った GPU 時間 = その人のプロセスが GPU メモリを確保していた GPU の数 × 時間（名前は各サーバーのアカウント名）。このアプリを開いている間、5 分ごとに記録しています。閉じている間は記録されません。",
    idle: "予約して使っていない時間 = 予約中のサーバーで、動いていない GPU（使用率 5% 未満かつメモリ 1 GB 未満）の数 × 時間。右の % はその人の予約時間に対する割合です。記録を始めてからの分だけで、履歴からの推定はしていません。",
  }[ST.metric];
  drawOverall(d); drawDaily(d, vals.slice(0, 5).map(([k]) => k));
}

const SVG = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs, text) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}

function drawPie(vals) {
  const svg = $("#pie"); svg.replaceChildren();
  let sl = vals.slice(0, 8);
  const rest = vals.slice(8).reduce((a, [, x]) => a + x, 0);
  if (rest > 0) sl = sl.concat([["その他", rest]]);
  const tot = sl.reduce((a, [, x]) => a + x, 0);
  const cx = 150, cy = 150, R = 130, r0 = 78;
  if (!tot) { svg.append(svgEl("circle", { cx, cy, r: (R + r0) / 2, fill: "none", stroke: "#2a2b2f", "stroke-width": R - r0 })); return; }
  let a = -Math.PI / 2;
  sl.forEach(([k, x], i) => {
    const da = (x / tot) * Math.PI * 2, a1 = a + Math.min(da, Math.PI * 2 - 1e-4);
    const p = (ang, rr) => `${cx + rr * Math.cos(ang)} ${cy + rr * Math.sin(ang)}`;
    const large = a1 - a > Math.PI ? 1 : 0;
    const path = svgEl("path", { d: `M ${p(a, R)} A ${R} ${R} 0 ${large} 1 ${p(a1, R)} L ${p(a1, r0)} A ${r0} ${r0} 0 ${large} 0 ${p(a, r0)} Z`,
      fill: k === "その他" ? "#5e5c64" : COLORS[i], stroke: "#18191c", "stroke-width": 2 });
    path.append(svgEl("title", {}, `${k}: ${fmtH(x)}（${(x / tot * 100).toFixed(1)}%）`));
    svg.append(path);
    if (x / tot > 0.06) {
      const m = (a + a1) / 2, rr = (R + r0) / 2;
      svg.append(svgEl("text", { x: cx + rr * Math.cos(m), y: cy + rr * Math.sin(m) + 4, "text-anchor": "middle", fill: "#101010", "font-size": 12, "font-weight": 700 }, `${Math.round(x / tot * 100)}%`));
    }
    a += da;
  });
  svg.append(svgEl("text", { x: cx, y: cy - 2, "text-anchor": "middle", fill: "#f2f2f2", "font-size": 22, "font-weight": 700 }, fmtH(tot)));
  svg.append(svgEl("text", { x: cx, y: cy + 18, "text-anchor": "middle", fill: "#8f8f8f", "font-size": 12 }, "GPU 時間"));
}

function axes(svg, w, h, box, ymax, yfmt, t0, t1, dayTicks) {
  const [x0, y0, x1, y1] = box;
  for (let i = 0; i <= 4; i++) {
    const y = y1 - (y1 - y0) * i / 4;
    svg.append(svgEl("line", { x1: x0, x2: x1, y1: y, y2: y, stroke: "#26282c" }));
    svg.append(svgEl("text", { x: x0 - 6, y: y + 4, "text-anchor": "end", fill: "#8f8f8f", "font-size": 11 }, yfmt(ymax * i / 4)));
  }
  const n = Math.min(8, Math.max(2, Math.floor((x1 - x0) / 110)));
  for (let i = 0; i <= n; i++) {
    const t = t0 + (t1 - t0) * i / n, x = x0 + (x1 - x0) * i / n, dt = new Date(t * 1000);
    const lab = dayTicks || t1 - t0 > 2 * 86400 ? `${dt.getMonth() + 1}/${dt.getDate()}` : `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
    svg.append(svgEl("text", { x, y: h - 4, "text-anchor": i === 0 ? "start" : i === n ? "end" : "middle", fill: "#8f8f8f", "font-size": 11 }, lab));
  }
}

function prep(svg) {
  svg.replaceChildren();
  const w = svg.clientWidth || 900, h = svg.clientHeight || 200;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  return [w, h];
}
function empty(svg, w, h, msg) { svg.append(svgEl("text", { x: w / 2, y: h / 2, "text-anchor": "middle", fill: "#8f8f8f", "font-size": 13 }, msg)); }

function drawOverall(d) {
  const svg = $("#line1"); const [w, h] = prep(svg);
  const s = d.series || [];
  if (s.length < 2) return empty(svg, w, h, "記録が 2 回以上たまると表示します");
  const box = [44, 10, w - 44, h - 22], [x0, y0, x1, y1] = box;
  const t0 = s[0][0], t1 = s[s.length - 1][0];
  const gmax = Math.max(1, ...s.map((p) => p[3]));
  axes(svg, w, h, box, 100, (v) => `${v.toFixed(0)}%`, t0, t1);
  const X = (t) => x0 + (x1 - x0) * (t - t0) / Math.max(t1 - t0, 1);
  // 動いている GPU の数 (面)
  let area = `M ${X(t0)} ${y1}`;
  s.forEach((p) => (area += ` L ${X(p[0])} ${y1 - (y1 - y0) * p[2] / gmax}`));
  area += ` L ${X(t1)} ${y1} Z`;
  svg.append(svgEl("path", { d: area, fill: "rgba(87,227,137,.16)", stroke: "rgba(87,227,137,.6)", "stroke-width": 1 }));
  for (let i = 0; i <= 4; i++) svg.append(svgEl("text", { x: x1 + 6, y: y1 - (y1 - y0) * i / 4 + 4, fill: "#57e389", "font-size": 11 }, `${Math.round(gmax * i / 4)}`));
  let line = "";
  s.forEach((p, i) => (line += `${i ? " L" : "M"} ${X(p[0])} ${y1 - (y1 - y0) * Math.min(100, p[1]) / 100}`));
  svg.append(svgEl("path", { d: line, fill: "none", stroke: "#62a0ea", "stroke-width": 1.8 }));
  svg.append(svgEl("text", { x: x0 + 8, y: y0 + 12, fill: "#62a0ea", "font-size": 12 }, "● 平均使用率（左）"));
  svg.append(svgEl("text", { x: x0 + 150, y: y0 + 12, fill: "#57e389", "font-size": 12 }, "■ 動いている GPU の数（右）"));
}

function drawDaily(d, tops) {
  const svg = $("#line2"); const [w, h] = prep(svg);
  const daily = (d.daily || {})[ST.metric] || {}, days = Object.keys(daily).sort();
  if (days.length < 2) return empty(svg, w, h, "2 日分以上の記録がたまると表示します");
  const box = [44, 10, w - 12, h - 22], [x0, y0, x1, y1] = box;
  const ts = days.map((x) => new Date(x + "T00:00:00").getTime() / 1000);
  const ymax = Math.max(1, ...days.flatMap((dd) => tops.map((k) => daily[dd][k] || 0)));
  axes(svg, w, h, box, ymax, (v) => `${v.toFixed(0)}h`, ts[0], ts[ts.length - 1], true);
  const X = (t) => x0 + (x1 - x0) * (t - ts[0]) / Math.max(ts[ts.length - 1] - ts[0], 1);
  tops.forEach((k, i) => {
    let p = "";
    days.forEach((dd, j) => (p += `${j ? " L" : "M"} ${X(ts[j])} ${y1 - (y1 - y0) * (daily[dd][k] || 0) / ymax}`));
    svg.append(svgEl("path", { d: p, fill: "none", stroke: COLORS[i], "stroke-width": 1.8 }));
    days.forEach((dd, j) => svg.append(svgEl("circle", { cx: X(ts[j]), cy: y1 - (y1 - y0) * (daily[dd][k] || 0) / ymax, r: 3, fill: "#18191c", stroke: COLORS[i], "stroke-width": 1.5 })));
    svg.append(svgEl("text", { x: x0 + 8 + i * 150, y: y0 + 12, fill: COLORS[i], "font-size": 12 }, `● ${k.slice(0, 16)}`));
  });
}

// ---------------- 起動 ----------------
$("#login-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  $("#login-err").textContent = "ログインしています…";
  try {
    await api("POST", "/api/login", { user: f.get("user"), password: f.get("password"), site: f.get("site") });
    e.target.reset(); $("#login-err").textContent = "";
    await poll();
  } catch (err) { $("#login-err").textContent = err.message; }
};
$("#btn-refresh").onclick = async () => { await api("POST", "/api/refresh", { detail: true }); toast("更新しています…"); setTimeout(poll, 2500); };
$("#btn-stats").onclick = openStats;
$("#btn-account").onclick = accountMenu;
$("#btn-quit").onclick = () => dialog("アプリを終了しますか？", "空きの通知と利用状況の記録も止まります。もう一度使うときは、アイコンから起動してください。", [
  ["やめる", "quiet"],
  ["終了", "danger", async () => { await api("POST", "/api/quit"); document.body.replaceChildren(el("p", "login", "終了しました。このタブは閉じてかまいません。")); }],
]);
$("#sort").value = S.sort;
$("#sort").onchange = (e) => { S.sort = e.target.value; localStorage.setItem("sort", S.sort); render(); };
$("#q").oninput = (e) => { S.query = e.target.value.trim().toLowerCase(); render(); };
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => b.closest("dialog").close()));
window.addEventListener("resize", () => { if ($("#stats").open && ST.redraw) renderStats(); });
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "r") { e.preventDefault(); $("#btn-refresh").click(); }
  if ((e.ctrlKey || e.metaKey) && e.key === "f") { e.preventDefault(); $("#q").focus(); }
});

render();
if (TOKEN) { poll().then(() => START_VIEW === "stats" && openStats()); setInterval(poll, 10000); setInterval(() => S.state && render(), 60000); }
