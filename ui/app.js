const API_BASE = "http://127.0.0.1:48123";
const POLL_MS = 700;

const $ = (id) => document.getElementById(id);
const root = document.documentElement;
const shell = $("shell");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const store = {
  get(key) { try { return localStorage.getItem(key); } catch (_e) { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch (_e) { /* storage blocked */ } },
};

/* ---------- Small animated helpers ---------- */

// Swap text with a roll. When `key` is unchanged the text updates in place
// (a counting percentage should tick, not roll).
function swap(el, text, key = text) {
  if (el.dataset.key === key) {
    const current = el.querySelector("span:not(.out)");
    if (current && current.textContent !== text) current.textContent = text;
    return;
  }
  const first = el.dataset.key === undefined;
  el.dataset.key = key;
  el.querySelectorAll(".out").forEach((n) => n.remove());
  for (const old of el.children) {
    old.className = "out";
    old.setAttribute("aria-hidden", "true");
    setTimeout(() => old.remove(), 180);
  }
  const span = document.createElement("span");
  span.textContent = text;
  span.title = el.tagName === "DD" ? text : "";
  if (!first) span.className = "in";
  el.appendChild(span);
}

function toast(message) {
  const box = $("toasts");
  while (box.children.length > 1) box.firstElementChild.remove();
  const node = document.createElement("div");
  node.className = "toast";
  node.textContent = message;
  box.appendChild(node);
  setTimeout(() => {
    node.classList.add("out");
    setTimeout(() => node.remove(), 200);
  }, 4600);
}

/* ---------- Window: open, minimize, restore, close ---------- */

const win = window.__TAURI__?.window?.getCurrentWindow?.() ?? null;
let minimized = false;
let leaving = null;

const HIDDEN = {
  open: { opacity: 0, transform: "scale(0.955) translateY(14px)" },
  minimize: { opacity: 0, transform: "scale(0.86) translateY(150px)" },
  close: { opacity: 0, transform: "scale(0.94)" },
};
const SHOWN = { opacity: 1, transform: "none" };

function windowIn(from) {
  leaving?.cancel();
  leaving = null;
  shell.animate([HIDDEN[from], SHOWN], {
    duration: reduced.matches ? 1 : 420,
    easing: "cubic-bezier(0.22, 1, 0.36, 1)",
  });
}

function windowOut(to) {
  leaving = shell.animate([SHOWN, HIDDEN[to]], {
    duration: reduced.matches ? 1 : to === "minimize" ? 230 : 180,
    easing: "cubic-bezier(0.5, 0, 0.75, 0)",
    fill: "forwards",
  });
  // A hidden page can pause animations, so never wait on `finished` alone.
  return Promise.race([leaving.finished.catch(() => {}), sleep(320)]);
}

async function checkRestored() {
  if (!minimized || !win) return;
  let still = false;
  try { still = await win.isMinimized(); } catch (_e) { /* treat as visible */ }
  if (minimized && !still) {
    minimized = false;
    windowIn("minimize");
  }
}

if (win) {
  windowIn("open");

  $("winMinBtn").addEventListener("click", async () => {
    if (minimized) return;
    await windowOut("minimize");
    try {
      await win.minimize();
      minimized = true;
      // Events below catch the restore. The timer is the backstop.
      const timer = setInterval(() => {
        checkRestored();
        if (!minimized) clearInterval(timer);
      }, 250);
    } catch (err) {
      console.error(err);
      windowIn("minimize");
    }
  });
  window.addEventListener("focus", checkRestored);
  document.addEventListener("visibilitychange", checkRestored);

  $("winCloseBtn").addEventListener("click", () => win.close());
  // Covers the button, Alt+F4 and the taskbar. Tauri destroys the window after this resolves.
  win.onCloseRequested(async () => {
    if (!minimized) await windowOut("close");
  });
}

/* ---------- Theme ---------- */

$("themeBtn").addEventListener("click", (e) => {
  const next = root.dataset.theme === "dark" ? "light" : "dark";
  const apply = () => { root.dataset.theme = next; };
  store.set("theme", next);
  if (!document.startViewTransition || reduced.matches) { apply(); return; }
  const r = e.currentTarget.getBoundingClientRect();
  const x = r.left + r.width / 2;
  const y = r.top + r.height / 2;
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.startViewTransition(apply).ready.then(() => {
    root.animate(
      { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: 520, easing: "cubic-bezier(0.4, 0, 0.1, 1)", pseudoElement: "::view-transition-new(root)" },
    );
  }).catch(() => {});
});

matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  if (!store.get("theme")) root.dataset.theme = e.matches ? "dark" : "light";
});

/* ---------- API ---------- */

async function post(path, body = {}) {
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return await res.json();
  } catch (err) {
    console.error(err);
    return { ok: false, error: "The background service did not answer." };
  }
}

/* ---------- State ---------- */

let state = null;
let misses = 0;
let prevLogs = null;
let lastFailed = false;
let country = "";
let wantProxy = store.get("proxy") !== "off";

// Work in flight that only the activity log can confirm: { ipBefore, until }
const pending = { rotate: null, country: null, check: null };
// After a click, keep the local value until the service has caught up.
const holds = {};
const hold = (key) => { holds[key] = Date.now() + 2500; };
const held = (key) => (holds[key] || 0) > Date.now();

const begin = (kind) => {
  lastFailed = false;
  pending[kind] = { ipBefore: state?.ip_info?.ip, until: Date.now() + 75000 };
};

const FAIL = /^(Rotate failed|IP check failed|Country switch failed|Connect error|Failed to save)/;
const LOOKED_UP = /^IP \(/;

const logKey = (l) => `${l.time}|${l.msg}`;

// The service sends a sliding window of lines. Find what was added since last time.
function freshLogs(prev, next) {
  for (let n = Math.min(prev.length, next.length); n > 0; n--) {
    let same = true;
    for (let i = 0; i < n && same; i++) same = logKey(prev[prev.length - n + i]) === logKey(next[i]);
    if (same) return next.slice(n);
  }
  return next;
}

function plainError(msg) {
  if (/could not determine public ip/i.test(msg)) return "Could not look up your IP. Check your internet connection and try again.";
  const detail = msg.replace(/^[^:]+:\s*/, "");
  if (msg.startsWith("Rotate failed")) return `Could not get a new IP. ${detail}`;
  if (msg.startsWith("Country switch failed")) return `Could not change country. ${detail}`;
  return detail;
}

function onLog(line) {
  const ok = LOOKED_UP.test(line.msg);
  const failed = FAIL.test(line.msg);
  if (!ok && !failed) return;
  lastFailed = failed;

  const { rotate } = pending;
  if (rotate && ok && rotate.ipBefore && rotate.ipBefore === state.ip_info?.ip) {
    toast("Tor gave you the same IP. Wait a few seconds, then rotate again.");
  }
  // Failed connects show in the status area and failed saves report themselves.
  if (failed && !/^(Connect error|Failed to save)/.test(line.msg)) toast(plainError(line.msg));
  if (pending.check) finishTool("check", ok);
  pending.rotate = pending.country = pending.check = null;
}

function renderLogs(logs) {
  const first = prevLogs === null;
  const added = first ? logs : freshLogs(prevLogs, logs);
  prevLogs = logs;
  if (!added.length) return;

  const log = $("log");
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  added.forEach((l) => {
    const row = document.createElement("p");
    const time = document.createElement("time");
    const text = document.createElement("span");
    time.textContent = l.time;
    text.textContent = l.msg;
    row.append(time, text);
    row.className = `${FAIL.test(l.msg) ? "bad " : ""}${first ? "" : "new"}`;
    log.appendChild(row);
  });
  while (log.children.length > 200) log.firstElementChild.remove();
  if (atEnd || first) log.scrollTop = log.scrollHeight;
  swap($("lastLog"), added[added.length - 1].msg, logKey(added[added.length - 1]));

  if (first) lastFailed = FAIL.test(logs[logs.length - 1].msg);
  else added.forEach(onLog);
}

function countryName(code) {
  if (!code) return "Any country";
  return state?.countries?.find((c) => c.code === code)?.name || code;
}

const known = (v) => (v && v !== "unknown" ? v : "");

// One view of the service state: { mode, title, sub, titleKey?, subKey? }
function describe(s) {
  const pct = Math.round(s.progress || 0);
  const label = s.progress_label || "";
  const ip = s.ip_info?.ip;

  if (s.mode === "downloading") return { mode: "downloading", title: "Installing Tor", sub: "First run only. This downloads Tor from torproject.org." };
  if (s.mode === "connecting") {
    const step = label.match(/\(([^)]+)\)/)?.[1];
    return { mode: "connecting", title: "Connecting", sub: step ? step[0].toUpperCase() + step.slice(1) : "Starting Tor" };
  }
  if (s.mode === "connected") {
    if (pending.country) return { mode: "rotating", title: "Changing country", sub: `Looking for an exit: ${countryName(country)}` };
    if (pending.rotate || (pct < 100 && !lastFailed)) return { mode: "rotating", title: "Getting a new IP", sub: "Building a new route through Tor" };
    if (ip && s.home_ip && ip === s.home_ip) return { mode: "leak", title: "Your home IP is showing", sub: "Disconnect, then connect again." };
    if (!s.proxy_enabled) return { mode: "partial", title: "Tor is running, system proxy is off", sub: `Only apps set to SOCKS5 127.0.0.1:${s.socks_port} are protected.` };
    const where = s.ip_via_tor && known(s.ip_info?.country);
    return { mode: "protected", title: "Protected", sub: where ? `Sites see you in ${where}.` : "Your traffic goes through Tor." };
  }
  if (label.startsWith("Error:")) return { mode: "error", title: "Could not connect", sub: label.slice(6).trim() };
  if (s.ip_via_tor) return { mode: "offline", title: "Not protected", sub: "Tor is running outside this app. The IP below is its exit." };
  return { mode: "offline", title: "Not protected", sub: "Sites can see your real IP address." };
}

/* ---------- Render ---------- */

const ipText = $("ipText");
let shownIp = null;

function fitIp() {
  const layer = ipText.querySelector(".ip-layer:not(.leaving)");
  if (!layer) return;
  ipText.style.fontSize = "";
  const room = $("ipBtn").parentElement.clientWidth - 34;
  const width = layer.offsetWidth;
  if (width > room) ipText.style.fontSize = `${Math.floor(54 * (room / width) * 10) / 10}px`;
}

function renderIp(ip, failed) {
  const text = ip || (failed ? "Unavailable" : "");
  if (text === ipText.dataset.shown) return;
  ipText.dataset.shown = text;
  shownIp = ip;
  ipText.querySelectorAll(".leaving, .ip-skel").forEach((n) => n.remove());
  const old = ipText.querySelector(".ip-layer");
  if (old) {
    old.style.fontSize = getComputedStyle(ipText).fontSize;
    old.className = "ip-layer leaving";
    setTimeout(() => old.remove(), 620);
  }
  $("ipBtn").disabled = !ip;
  $("ipBtn").setAttribute("aria-label", ip ? `Copy IP address ${ip}` : failed ? "IP address unavailable" : "Looking up your IP address");
  if (!text) {
    const skel = document.createElement("span");
    skel.className = "ip-skel";
    ipText.appendChild(skel);
    return;
  }
  const layer = document.createElement("span");
  layer.className = "ip-layer entering";
  [...text].forEach((ch, i) => {
    const b = document.createElement("b");
    b.textContent = ch;
    b.style.setProperty("--c", i);
    layer.appendChild(b);
  });
  ipText.appendChild(layer);
  fitIp();
}

window.addEventListener("resize", fitIp);

function setSwitch(el, on) { el.setAttribute("aria-checked", String(on)); }

function render() {
  const s = state;
  const now = Date.now();
  for (const k in pending) {
    if (pending[k] && now > pending[k].until) {
      if (k === "check") finishTool("check", false);
      pending[k] = null;
      lastFailed = true;
    }
  }

  const view = describe(s);
  const { mode } = view;
  const working = mode === "connecting" || mode === "downloading";
  const rotating = mode === "rotating";
  const connected = s.mode === "connected";

  if (shell.dataset.mode !== mode) {
    if (mode === "protected") {
      $("statusDot").classList.remove("ping");
      void $("statusDot").offsetWidth;
      $("statusDot").classList.add("ping");
    }
    shell.dataset.mode = mode;
  }
  shell.classList.toggle("busy", working || rotating);
  swap($("statusTitle"), view.title);
  swap($("statusSub"), view.sub);

  const info = s.ip_info;
  renderIp(info?.ip || "", lastFailed);
  const missing = lastFailed ? "Unavailable" : "Looking up";
  const place = [known(info?.city), known(info?.country)].filter(Boolean).join(", ");
  swap($("factLocation"), info ? place || "Unknown" : missing);
  swap($("factIsp"), info ? known(info.isp) || "Unknown" : missing);
  swap($("factTz"), info ? known(info.timezone) || "Unknown" : missing);

  setRoute(
    working ? "building" : rotating ? "searching" : connected ? "live" : "direct",
    (s.progress || 0) / 100,
    connected && !rotating && s.ip_via_tor ? info?.country_code || "" : country,
  );

  const pct = Math.round(s.progress || 0);
  const main = $("mainBtn");
  main.classList.toggle("working", working);
  main.classList.toggle("btn-solid", !working && !connected);
  main.disabled = s.busy || working;
  $("mainFill").style.transform = `scaleX(${working ? pct / 100 : 0})`;
  if (working) swap($("mainLabel"), `${mode === "downloading" ? "Installing" : "Connecting"} ${pct}%`, mode);
  else swap($("mainLabel"), connected ? "Disconnect" : mode === "error" ? "Try again" : "Connect");

  const rotate = $("rotateBtn");
  rotate.classList.toggle("working", rotating);
  rotate.classList.toggle("btn-solid", connected);
  rotate.disabled = rotating || s.busy || !(connected || s.ip_via_tor);
  swap($("rotateLabel"), rotating ? "Rotating" : "Rotate IP");

  if (!held("country") && !pending.country) country = s.target_country || "";
  swap($("selectValue"), countryName(country));
  $("selectTrigger").disabled = s.busy || rotating;
  if ($("selectTrigger").disabled) closeSelect(false);

  if (!held("proxy")) setSwitch($("proxySwitch"), connected ? s.proxy_enabled : wantProxy);
  $("proxySwitch").disabled = s.busy || rotating;

  if (!held("auto")) showAuto(s.auto_rotate_enabled, s.auto_rotate_minutes);
  $("autoSwitch").disabled = false;

  $("homeHint").textContent = s.home_ip ? "Saved" : "Not set";
  document.querySelectorAll(".tool").forEach((t) => {
    // Saving while on Tor would store the exit's address as home.
    const blocked = t.dataset.tool === "home" && (s.mode !== "offline" || s.ip_via_tor);
    t.disabled = blocked || !!t.dataset.state;
  });
}

function renderUnreachable() {
  shell.dataset.mode = "unreachable";
  shell.classList.remove("busy");
  swap($("statusTitle"), "Background service is not running");
  swap($("statusSub"), "Close IP Changer and open it again to restart it.");
  swap($("mainLabel"), "Connect");
  swap($("rotateLabel"), "Rotate IP");
  $("mainBtn").classList.remove("working");
  $("rotateBtn").classList.remove("working");
  setRoute("direct", 0, "");
  closeSelect(false);
  ["mainBtn", "rotateBtn", "selectTrigger", "proxySwitch", "autoSwitch"].forEach((id) => { $(id).disabled = true; });
  document.querySelectorAll(".tool").forEach((t) => { t.disabled = true; });
}

async function poll() {
  try {
    const res = await fetch(`${API_BASE}/api/state`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state = await res.json();
    misses = 0;
  } catch (_err) {
    misses += 1;
    if (misses >= 3) renderUnreachable();
    return;
  }
  if (state.logs?.length) renderLogs(state.logs);
  render();
}

(async function loop() {
  for (;;) {
    try { await poll(); } catch (err) { console.error(err); }
    await sleep(POLL_MS);
  }
})();

/* ---------- Actions ---------- */

async function connect() {
  state.busy = true;
  render();
  const res = await post("/api/connect", { country, enable_proxy: wantProxy });
  if (!res.ok) toast(res.error || "Could not connect. Try again.");
  poll();
}

$("mainBtn").addEventListener("click", async () => {
  if (!state || state.busy) return;
  if (state.mode !== "connected") { connect(); return; }
  pending.rotate = pending.country = null;
  $("mainBtn").disabled = true;
  const res = await post("/api/disconnect");
  if (!res.ok) toast(res.error || "Could not disconnect. Try again.");
  poll();
});

$("rotateBtn").addEventListener("click", async () => {
  if (state.mode === "connected") {
    begin("rotate");
    render();
  }
  const res = await post("/api/rotate");
  if (!res.ok) {
    pending.rotate = null;
    toast(res.error);
    render();
  }
});

let copyTimer = 0;
$("ipBtn").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(shownIp);
  } catch (_err) {
    toast("Could not copy. Windows blocked clipboard access.");
    return;
  }
  $("ipBtn").classList.add("copied");
  clearTimeout(copyTimer);
  copyTimer = setTimeout(() => $("ipBtn").classList.remove("copied"), 1500);
});

$("proxySwitch").addEventListener("click", async (e) => {
  const on = e.currentTarget.getAttribute("aria-checked") !== "true";
  wantProxy = on;
  store.set("proxy", on ? "on" : "off");
  setSwitch(e.currentTarget, on);
  if (state.mode !== "connected") return;
  hold("proxy");
  if (on) {
    // The service only sets the proxy while connecting, so reconnect to apply it.
    toast("Reconnecting to turn the system proxy on.");
    connect();
  } else {
    const res = await post("/api/reset-proxy");
    if (!res.ok) { holds.proxy = 0; toast(res.error); }
    poll();
  }
});

/* ---------- Auto-rotate ---------- */

const segs = [...$("seg").querySelectorAll("button")];
let autoMinutes = 5;

function showAuto(on, minutes) {
  autoMinutes = minutes;
  setSwitch($("autoSwitch"), on);
  $("autoReveal").classList.toggle("open", on);
  $("autoReveal").inert = !on;
  const at = segs.findIndex((b) => Number(b.dataset.min) === minutes);
  $("seg").querySelector(".seg-thumb").style.opacity = at < 0 ? "0" : "1";
  if (at >= 0) $("seg").style.setProperty("--seg", at);
  segs.forEach((b, i) => {
    b.setAttribute("aria-checked", String(i === at));
    b.tabIndex = i === Math.max(0, at) ? 0 : -1;
  });
}

async function sendAuto(on, minutes) {
  hold("auto");
  showAuto(on, minutes);
  const res = await post("/api/auto-rotate", { enabled: on, minutes });
  if (!res.ok) { holds.auto = 0; toast(res.error); render(); }
}

$("autoSwitch").addEventListener("click", (e) => {
  sendAuto(e.currentTarget.getAttribute("aria-checked") !== "true", autoMinutes);
});
segs.forEach((b, i) => {
  b.addEventListener("click", () => sendAuto(true, Number(b.dataset.min)));
  b.addEventListener("keydown", (e) => {
    const move = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!move) return;
    e.preventDefault();
    const next = segs[(i + move + segs.length) % segs.length];
    sendAuto(true, Number(next.dataset.min));
    next.focus();
  });
});

/* ---------- Country select ---------- */

const select = $("select");
const list = $("selectList");
const input = $("selectInput");
let active = -1;

const isOpen = () => select.classList.contains("open");

function setActive(i, scroll) {
  const opts = [...list.querySelectorAll(".opt")];
  active = opts.length ? Math.max(0, Math.min(opts.length - 1, i)) : -1;
  opts.forEach((o, n) => o.classList.toggle("active", n === active));
  const hl = list.querySelector(".select-hl");
  hl.style.opacity = active < 0 ? "0" : "1";
  if (active < 0) { input.removeAttribute("aria-activedescendant"); return; }
  hl.style.transform = `translateY(${opts[active].offsetTop}px)`;
  input.setAttribute("aria-activedescendant", opts[active].id);
  if (scroll) opts[active].scrollIntoView({ block: "nearest" });
}

function buildList() {
  const q = input.value.trim().toLowerCase();
  const items = state.countries
    .map((c) => ({ code: c.code, name: countryName(c.code) }))
    .filter((c) => !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase() === q);
  list.innerHTML = '<div class="select-hl"></div>';
  items.forEach((c, i) => {
    const opt = document.createElement("div");
    opt.className = "opt";
    opt.id = `opt-${c.code || "any"}`;
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", String(c.code === country));
    opt.innerHTML = '<span></span><small></small><svg class="ico" aria-hidden="true"><use href="#i-check"/></svg>';
    opt.children[0].textContent = c.name;
    opt.children[1].textContent = c.code;
    opt.addEventListener("pointermove", () => { if (active !== i) setActive(i, false); });
    opt.addEventListener("click", () => choose(c.code));
    list.appendChild(opt);
  });
  list.hidden = !items.length;
  $("selectEmpty").hidden = !!items.length;
  setActive(q ? 0 : items.findIndex((c) => c.code === country), true);
}

function openSelect() {
  input.value = "";
  select.classList.add("open");
  $("selectPop").inert = false;
  $("selectTrigger").setAttribute("aria-expanded", "true");
  buildList();
  input.focus();
}

function closeSelect(refocus) {
  if (!isOpen()) return;
  select.classList.remove("open");
  $("selectPop").inert = true;
  $("selectTrigger").setAttribute("aria-expanded", "false");
  if (refocus) $("selectTrigger").focus();
}

async function choose(code) {
  closeSelect(true);
  if (code === country) return;
  country = code;
  hold("country");
  if (state.mode === "connected") begin("country");
  render();
  const res = await post("/api/country", { country: code });
  if (!res.ok) {
    holds.country = 0;
    pending.country = null;
    toast(res.error);
    render();
  }
}

$("selectTrigger").addEventListener("click", () => (isOpen() ? closeSelect(true) : openSelect()));
$("selectTrigger").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" && !isOpen()) { e.preventDefault(); openSelect(); }
});
input.addEventListener("input", buildList);
input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); setActive(active + 1, true); }
  else if (e.key === "ArrowUp") { e.preventDefault(); setActive(active - 1, true); }
  else if (e.key === "Enter") { e.preventDefault(); list.querySelectorAll(".opt")[active]?.click(); }
  else if (e.key === "Escape") { e.stopPropagation(); closeSelect(true); }
  else if (e.key === "Tab") closeSelect(true);
});
document.addEventListener("pointerdown", (e) => {
  if (isOpen() && !select.contains(e.target)) closeSelect(false);
});

/* ---------- Tools ---------- */

const toolBtn = (name) => document.querySelector(`[data-tool="${name}"]`);

function startTool(name) {
  toolBtn(name).dataset.state = "busy";
  toolBtn(name).disabled = true;
}

function finishTool(name, ok) {
  const btn = toolBtn(name);
  const clear = () => {
    delete btn.dataset.state;
    if (state) render();
  };
  if (!ok) { clear(); return; }
  btn.dataset.state = "done";
  setTimeout(clear, 1500);
}

async function runTool(name, path, done) {
  startTool(name);
  const [res] = await Promise.all([post(path), sleep(400)]);
  finishTool(name, res.ok);
  toast(res.ok ? done : res.error || "That did not work. Try again.");
  poll();
}

const TOOLS = {
  async check() {
    startTool("check");
    begin("check");
    const res = await post("/api/check-ip");
    if (!res.ok) { pending.check = null; finishTool("check", false); toast(res.error); }
  },
  home: () => runTool("home", "/api/save-home", "Home IP saved. You get a warning if it ever shows while connected."),
  ext: () => runTool("ext", "/api/open-ext", "Extension folder opened."),
  proxy: () => runTool("proxy", "/api/reset-proxy", "Windows proxy is off."),
  chrome: () => openDialog(),
};
$("tools").addEventListener("click", (e) => {
  const btn = e.target.closest(".tool");
  if (btn && !btn.disabled) TOOLS[btn.dataset.tool]();
});

/* ---------- Dialog ---------- */

const dialog = $("chromeDialog");

function openDialog() {
  shell.classList.add("dialog-on");
  dialog.showModal();
}

async function closeDialog() {
  if (!dialog.open || dialog.classList.contains("closing")) return;
  dialog.classList.add("closing");
  shell.classList.remove("dialog-on");
  await sleep(reduced.matches ? 0 : 150);
  dialog.close();
  dialog.classList.remove("closing");
}

dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeDialog(); });
dialog.addEventListener("click", (e) => { if (e.target === dialog && !inside(e, dialog)) closeDialog(); });
$("dlgCancel").addEventListener("click", closeDialog);
$("dlgOk").addEventListener("click", () => {
  closeDialog();
  runTool("chrome", "/api/restart-chrome", "Chrome is restarting.");
});

function inside(e, el) {
  const r = el.getBoundingClientRect();
  return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
}

/* ---------- Activity drawer ---------- */

function setDrawer(open) {
  $("drawer").classList.toggle("open", open);
  $("drawer").inert = !open;
  $("scrim").classList.toggle("on", open);
  $("drawerBtn").setAttribute("aria-expanded", String(open));
  if (open) $("log").scrollTop = $("log").scrollHeight;
}

$("drawerBtn").addEventListener("click", () => setDrawer(!$("drawer").classList.contains("open")));
$("scrim").addEventListener("click", () => setDrawer(false));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !dialog.open) setDrawer(false);
});
