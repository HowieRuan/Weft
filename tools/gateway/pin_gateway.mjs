#!/usr/bin/env node
/**
 * pin_gateway.mjs — put a PIN gate in front of a loopback-only web UI and
 * reverse-proxy HTTP + WebSocket to it (zero dependencies).
 *
 * Why this exists: many local agent UIs (DSH/OpenCode/…) only listen on
 * 127.0.0.1 and authenticate with a long-lived token printed in a log file.
 * Publishing them with `tailscale serve` would leak that token to every
 * browser/history; the gateway instead mints a 30-day upstream cookie itself,
 * keeps it in memory, and gives humans a short-lived per-tab PIN session.
 *
 * Per-instance auth modes:
 *   tab   (default) credential lives in sessionStorage only; closing the tab
 *         ends it. A small injected guard script attaches it to fetch/XHR/WS.
 *   pin   60-minute session cookie (no Max-Age).
 *   basic HTTP Basic (no cookie/logout; not recommended).
 *
 * Upstream token discovery: json | file | log | remote-log | remote-file.
 * `remote-log` reads the peer's web.log through a read-only file agent, which
 * is what makes the gateway survive upstream restarts/token rotation.
 *
 * Usage:  node pin_gateway.mjs <config.json>
 */
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import path from "node:path";

const CONFIG_PATH =
  process.argv[2] || path.join(process.env.WEFT_ROOT || ".", "gateway.json");
const cfg = JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8").replace(/^\uFEFF/, ""));

const SECRET_FILE = cfg.secretFile;
const LOG_FILE = cfg.logFile || "";
const PIN_FILE = cfg.pinFile;
const TOKEN_IDLE_MIN = Number(cfg.tokenIdleMinutes || 720);

function log(...parts) {
  const line = new Date().toISOString().replace("T", " ").slice(0, 19) + " " + parts.join(" ");
  process.stderr.write(line + "\n");
  if (LOG_FILE) {
    try {
      fs.appendFileSync(LOG_FILE, line + "\n");
    } catch {}
  }
}

function readTrim(file, fallback = "") {
  try {
    return fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "").trim();
  } catch {
    return fallback;
  }
}

function ensureSecret() {
  let s = readTrim(SECRET_FILE);
  if (s.length >= 32) return s;
  s = crypto.randomBytes(32).toString("base64url");
  fs.mkdirSync(path.dirname(SECRET_FILE), { recursive: true });
  fs.writeFileSync(SECRET_FILE, s + "\n", { mode: 0o600 });
  return s;
}
const SECRET = ensureSecret();

function hmac(data) {
  return crypto.createHmac("sha256", SECRET).update(data).digest("base64url");
}

// ------------------------------------------------------------------ 标签页凭证（tab 模式）
/**
 * 纯服务端 token 表：登录发一枚，浏览器放 sessionStorage，请求时带 X-DSG-Token
 * （WebSocket/EventSource 只能带 query gw=）。关标签页时页面 best-effort 注销。
 */
const tabTokens = new Map(); // token -> { inst, exp, seen }

function issueToken(inst) {
  pruneMap(tabTokens);
  const tok = crypto.randomBytes(24).toString("base64url");
  tabTokens.set(tok, { inst, exp: Date.now() + 24 * 3600_000, seen: Date.now() });
  return tok;
}

function tokenValid(inst, tok) {
  const rec = tabTokens.get(tok);
  if (!rec || rec.inst !== inst) return false;
  const now = Date.now();
  if (rec.exp < now || now - rec.seen > TOKEN_IDLE_MIN * 60_000) {
    tabTokens.delete(tok);
    return false;
  }
  rec.seen = now;
  return true;
}

function requestToken(req) {
  const h = req.headers["x-dsg-token"];
  if (typeof h === "string" && h) return h;
  try {
    const u = new URL(req.url || "/", "http://gw.invalid");
    return u.searchParams.get("gw") || "";
  } catch {
    return "";
  }
}

function pruneMap(map, max = 10000) {
  const now = Date.now();
  for (const [key, value] of map) {
    if ((value.exp && value.exp < now) || (value.until && value.until < now)) map.delete(key);
  }
  while (map.size > max) map.delete(map.keys().next().value);
}

function normalizedPathname(req) {
  let raw = String(req.url || "/").split("?")[0];
  try { raw = new URL(raw, "http://gateway.invalid").pathname; } catch { return "/__invalid"; }
  let decoded = raw;
  try { decoded = decodeURIComponent(raw); } catch { return "/__invalid"; }
  // Reject anything that could be decoded a second time, NUL/backslash, and
  // dot-segments. The value returned here is the value we authorize AND forward.
  if (!decoded.startsWith("/") || decoded.includes("\0") || decoded.includes("\\") ||
      decoded.includes("%") || /%(?:2e|2f|5c)/i.test(decoded)) return "/__invalid";
  if (decoded.split("/").some((s) => s === "." || s === "..")) return "/__invalid";
  return decoded;
}

function sanitizeUpstreamPath(req, pathname) {
  try {
    const u = new URL(req.url || "/", "http://gateway.invalid");
    // Do NOT use searchParams.delete("gw"): DSH plugin URLs use a leading "??"
    // query (e.g. /plugins/??@deepseek-ai/...&rev=...). URLSearchParams would
    // re-encode and corrupt that query, making every module bundle 404.
    const parts = (u.search || "").replace(/^\?/, "").split("&")
      .filter((p) => p && !/^gw(?:=|$)/.test(p));
    return encodeURI(pathname || "/") + (parts.length ? "?" + parts.join("&") : "");
  } catch {
    return "/";
  }
}

function isPublicPath(pathname) {
  if (pathname === "/__health" || pathname === "/__login" || pathname === "/__logout" ||
      pathname === "/__gw.js" || pathname === "/favicon.ico" ||
      pathname === "/manifest.webmanifest" || pathname === "/site.webmanifest" ||
      pathname === "/social-share.png" || pathname === "/plugins/" || pathname === "/plugins") return true;
  // Root icon files referenced by the DSH HTML (relative ./favicon.svg etc.).
  if (/^\/(?:favicon(?:-dark)?\.(?:ico|svg|png)|apple-touch-icon(?:-\d+)?\.png)$/.test(pathname)) return true;
  // Exact, per-segment asset names only. No dot-segments, no empty segments.
  // /plugins/ is DSH's module bundle path; it is static JS, not user data. The
  // browser loads it via <script>/<link> without custom headers, so it must be
  // public for the authenticated UI shell to boot.
  return /^\/(?:assets|static|icons|plugins)\/[A-Za-z0-9._~@%+-]+(?:\/[A-Za-z0-9._~@%+-]+)*$/.test(pathname);
}

// ------------------------------------------------------------------ cookie 凭证（pin 模式）
function signSession(inst, ttlMs) {
  const payload = Buffer.from(JSON.stringify({ i: inst, exp: Date.now() + ttlMs })).toString("base64url");
  return payload + "." + hmac(payload);
}

function verifySession(inst, value) {
  if (!value || !value.includes(".")) return false;
  const [payload, sig] = value.split(".");
  if (!payload || !sig) return false;
  const a = Buffer.from(sig);
  const b = Buffer.from(hmac(payload));
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return false;
  try {
    const p = JSON.parse(Buffer.from(payload, "base64url").toString("utf8"));
    return p.i === inst && typeof p.exp === "number" && p.exp >= Date.now();
  } catch {
    return false;
  }
}

function parseCookies(req) {
  const out = {};
  for (const part of (req.headers.cookie || "").split(";")) {
    const i = part.indexOf("=");
    if (i < 0) continue;
    const key = part.slice(0, i).trim();
    let value = part.slice(i + 1).trim();
    try { value = decodeURIComponent(value); } catch { value = ""; }
    out[key] = value;
  }
  return out;
}

function cookieName(inst) {
  return "dsg_" + inst;
}

// ------------------------------------------------------------------ 登录限速
const attempts = new Map();

function rateState(ip) {
  pruneMap(attempts);
  const now = Date.now();
  let st = attempts.get(ip);
  if (!st) {
    st = { n: 0, until: 0 };
    attempts.set(ip, st);
  }
  if (st.until && st.until > now) return { locked: true, wait: Math.ceil((st.until - now) / 1000) };
  if (st.until && st.until <= now) {
    st.n = 0;
    st.until = 0;
  }
  return { locked: false };
}

function rateFail(ip) {
  const st = attempts.get(ip) || { n: 0, until: 0 };
  st.n += 1;
  if (st.n >= 5) {
    st.until = Date.now() + 60_000;
    st.n = 0;
    log("login lockout for", ip, "60s");
  }
  attempts.set(ip, st);
}

function clientIp(req) {
  // Prefer the real socket address: X-Forwarded-For is client-controlled and
  // would let an attacker rotate the login rate-limit bucket. Only when the
  // gateway is explicitly behind a trusted proxy opt in via config:
  //   cfg.trustForwardedFor === true
  if (cfg.trustForwardedFor === true) {
    const xff = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
    if (xff) return xff;
  }
  return req.socket.remoteAddress || "?";
}

// ------------------------------------------------------------------ 上游凭据
const state = new Map();
function stateOf(inst) {
  if (!state.has(inst.name)) state.set(inst.name, { cookie: "", token: "", at: 0, up: false });
  return state.get(inst.name);
}

function upstreamOrigin(inst) {
  return new URL(inst.upstream).origin;
}

function upstreamAuthority(inst) {
  return inst.upstreamHost || new URL(inst.upstream).host;
}

function requestRaw(urlStr, { method = "GET", headers = {}, timeout = 8000 } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(urlStr);
    const req = http.request(
      { host: u.hostname, port: u.port || 80, method, path: u.pathname + u.search, headers, timeout },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () =>
          resolve({
            status: res.statusCode,
            headers: res.headers,
            body: Buffer.concat(chunks).toString("utf8"),
          }),
        );
      },
    );
    req.on("timeout", () => req.destroy(new Error("upstream timeout")));
    req.on("error", reject);
    req.end();
  });
}

function tokensFromLog(text, limit = 6) {
  const found = [...text.matchAll(/token=([A-Za-z0-9_-]{16,})/g)].map((m) => m[1]);
  const uniq = [];
  for (let i = found.length - 1; i >= 0 && uniq.length < limit; i--) {
    if (!uniq.includes(found[i])) uniq.push(found[i]);
  }
  return uniq;
}

async function resolveTokens(inst) {
  const t = inst.token || {};
  if (t.kind === "file") {
    const v = readTrim(t.path);
    return v ? [v] : [];
  }
  if (t.kind === "json") {
    try {
      const obj = JSON.parse(readTrim(t.path));
      const v = String(obj[t.key] || "").trim();
      return v ? [v] : [];
    } catch {
      return [];
    }
  }
  if (t.kind === "log") {
    return tokensFromLog(readTrim(t.logPath));
  }
  if (t.kind === "remote-log") {
    const nodeToken = readTrim(t.nodeTokenFile);
    const url = t.nodeUrl.replace(/\/+$/, "") + "/api/raw?path=" + encodeURIComponent(t.logPath);
    const r = await requestRaw(url, { headers: { "X-Node-Token": nodeToken } });
    if (r.status !== 200) throw new Error("remote log HTTP " + r.status);
    return tokensFromLog(r.body);
  }
  if (t.kind === "remote-file") {
    const nodeToken = readTrim(t.nodeTokenFile);
    const url = t.nodeUrl.replace(/\/+$/, "") + "/api/raw?path=" + encodeURIComponent(t.path);
    const r = await requestRaw(url, { headers: { "X-Node-Token": nodeToken } });
    if (r.status !== 200) throw new Error("remote file HTTP " + r.status);
    const m = r.body.match(/[A-Za-z0-9_-]{24,}/);
    return m ? [m[0]] : [];
  }
  throw new Error("unknown token source " + JSON.stringify(t.kind));
}

async function mintCookie(inst, token) {
  const base = upstreamOrigin(inst);
  const r = await requestRaw(base + "/?token=" + encodeURIComponent(token), {
    headers: { Host: upstreamAuthority(inst), "User-Agent": "dsh-gateway" },
  });
  const setCookie = r.headers["set-cookie"];
  if (!setCookie || !setCookie.length) {
    if (r.status === 303) throw new Error("DSH accepted the token but sent no cookie (Host mismatch?)");
    throw new Error("token rejected: HTTP " + r.status);
  }
  return setCookie.map((c) => c.split(";")[0]).join("; ");
}

async function ensureUpstream(inst, force = false) {
  const st = stateOf(inst);
  if (!force && st.cookie && Date.now() - st.at < 6 * 3600_000) return st;
  const tokens = await resolveTokens(inst);
  if (!tokens.length) throw new Error("no token found for " + inst.name);
  let lastErr = null;
  for (const tok of tokens) {
    try {
      const cookie = await mintCookie(inst, tok);
      st.cookie = cookie;
      st.token = tok;
      st.at = Date.now();
      st.up = true;
      log("upstream ok", inst.name, "token hash=",
        crypto.createHash("sha256").update(tok).digest("hex").slice(0, 8));
      return st;
    } catch (e) {
      lastErr = e;
    }
  }
  st.cookie = "";
  st.up = false;
  throw lastErr || new Error("all tokens rejected");
}

// ------------------------------------------------------------------ 注入的守卫脚本
const GUARD_JS = String.raw`
(function () {
  var out = {};
  out.js = true;
})();
`;

function guardScript() {
  return String.raw`
(function () {
  var s = document.currentScript;
  var inst = (s && s.getAttribute("data-inst")) || "";
  var label = (s && s.getAttribute("data-label")) || inst;
  var KEY = "dsg_" + inst;
  var tok = "";
  try { tok = sessionStorage.getItem(KEY) || ""; } catch (e) {}
  if (!tok) {
    try {
      tok = new URL(location.href).searchParams.get("gw") || "";
      if (tok) sessionStorage.setItem(KEY, tok);
    } catch (e) {}
  }
  try {
    var clean = new URL(location.href);
    if (clean.searchParams.has("gw")) {
      clean.searchParams.delete("gw");
      history.replaceState(null, "", clean.pathname + clean.search + clean.hash);
    }
  } catch (e) {}
  window.__gwTok = tok;

  function sameWsOrHttp(u) {
    // DSH opens its stream socket as an absolute wss:// URL. A WebSocket URL's
    // origin is "wss://host", which never equals the page's "https://host"
    // origin; comparing .origin would drop the ?gw= token and the UI would sit
    // in "reconnecting" forever. Compare host + compatible scheme instead.
    try {
      var x = new URL(String(u), location.href);
      if (x.host !== location.host) return false;
      if (x.protocol === location.protocol) return true;
      if (location.protocol === "https:" && x.protocol === "wss:") return true;
      if (location.protocol === "http:" && x.protocol === "ws:") return true;
      return false;
    } catch (e) { return false; }
  }
  function withQuery(u) {
    if (!window.__gwTok) return u;
    if (!sameWsOrHttp(u)) return u;
    u = String(u);
    return u + (u.indexOf("?") < 0 ? "?" : "&") + "gw=" + encodeURIComponent(window.__gwTok);
  }

  var of = window.fetch;
  if (of) {
    window.fetch = function (input, init) {
      init = init || {};
      var same = true;
      try { same = new URL(String(input), location.href).origin === location.origin; } catch (e) { same = false; }
      if (window.__gwTok && same) {
        try {
          var h = new Headers(init.headers || {});
          h.set("X-DSG-Token", window.__gwTok);
          init.headers = h;
        } catch (e) {}
      }
      return of.call(this, input, init);
    };
  }

  var ox = XMLHttpRequest.prototype.open;
  var os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__gw = true;
    try { this.__gw = new URL(String(url), location.href).origin === location.origin; } catch (e) { this.__gw = false; }
    return ox.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    try {
      if (window.__gwTok && this.__gw) this.setRequestHeader("X-DSG-Token", window.__gwTok);
    } catch (e) {}
    return os.apply(this, arguments);
  };

  var OW = window.WebSocket;
  if (OW) {
    function GW(u, p) {
      var url = withQuery(String(u));
      return p ? new OW(url, p) : new OW(url);
    }
    GW.prototype = OW.prototype;
    GW.CONNECTING = 0; GW.OPEN = 1; GW.CLOSING = 2; GW.CLOSED = 3;
    window.WebSocket = GW;
  }

  var OE = window.EventSource;
  if (OE) {
    function GE(u, c) {
      return new OE(withQuery(String(u)), c);
    }
    GE.prototype = OE.prototype;
    window.EventSource = GE;
  }

  if (window.__gwTok) {
    window.addEventListener("pagehide", function () {
      try {
        var fd = new FormData();
        fd.append("gw", window.__gwTok);
        fd.append("i", inst);
        navigator.sendBeacon("/__logout", fd);
      } catch (e) {}
    });
    return;
  }

  function esc(x) {
    return String(x).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  var box = document.createElement("div");
  box.id = "__gw_gate";
  box.setAttribute("style", [
    "position:fixed", "inset:0", "z-index:2147483647", "display:flex",
    "align-items:center", "justify-content:center", "background:#0f1115",
    "color:#e6e8ee", "font:15px/1.6 system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif"
  ].join(";"));
  box.innerHTML =
    '<div style="width:min(92vw,360px);background:#171a21;border:1px solid #252a35;border-radius:16px;padding:24px">' +
    '<div style="font-size:20px;font-weight:600;margin-bottom:6px">' + esc(label) + '</div>' +
    '<div style="color:#8b93a7;font-size:13px;margin-bottom:18px">输入看板 PIN。凭证只存在这个标签页，关掉就失效。</div>' +
    '<form id="__gw_form">' +
    '<input id="__gw_pin" type="password" inputmode="numeric" autocomplete="off" placeholder="PIN" ' +
    'style="box-sizing:border-box;width:100%;padding:12px 14px;border-radius:11px;border:1px solid #252a35;background:transparent;color:#e6e8ee;font-size:19px;letter-spacing:6px;text-align:center;outline:none">' +
    '<button type="submit" style="width:100%;margin-top:14px;padding:11px;border-radius:11px;border:0;background:#6366f1;color:#fff;font-size:15px;cursor:pointer">进入</button>' +
    '</form>' +
    '<div id="__gw_err" style="color:#ef4444;font-size:13px;margin-top:10px;min-height:18px"></div>' +
    '</div>';
  (document.documentElement || document).appendChild(box);
  var pinEl = box.querySelector("#__gw_pin");
  var errEl = box.querySelector("#__gw_err");
  try { pinEl.focus(); } catch (e) {}
  box.querySelector("#__gw_form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var pin = pinEl.value || "";
    errEl.textContent = "验证中…";
    var body = "pin=" + encodeURIComponent(pin) + "&i=" + encodeURIComponent(inst);
    fetch("/__login", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json" },
      body: body
    })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j && j.ok && j.token) {
          try { sessionStorage.setItem(KEY, j.token); } catch (e) {}
          location.reload();
        } else {
          errEl.textContent = (j && j.error) || "PIN 不对";
          pinEl.value = "";
          pinEl.focus();
        }
      })
      .catch(function () { errEl.textContent = "网络错误，重试"; });
  });
})();
`;
}

function injectGuard(html, inst) {
  const name = inst.name.replace(/"/g, "");
  const label = String(inst.label || inst.name).replace(/"/g, "");
  const tag =
    '<script src="/__gw.js" data-inst="' + name + '" data-label="' + label + '"></script>';
  const m = html.match(/<head[^>]*>/i);
  if (m && m.index !== undefined) {
    const at = m.index + m[0].length;
    return html.slice(0, at) + tag + html.slice(at);
  }
  return tag + html;
}

// ------------------------------------------------------------------ 页面
const CSS = `
:root{--bg:#0f1115;--card:#171a21;--ink:#e6e8ee;--muted:#8b93a7;--line:#252a35;--brand:#6366f1;--bad:#ef4444}
@media(prefers-color-scheme:light){:root{--bg:#f5f6f8;--card:#fff;--ink:#1a1d24;--muted:#6b7280;--line:#e5e7eb}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--ink);
font:15px/1.6 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:26px 24px;width:min(92vw,380px)}
h1{font-size:20px;margin:0 0 6px}
.sub{color:var(--muted);font-size:13px;margin-bottom:20px;line-height:1.55}
input[type=password]{width:100%;padding:12px 14px;border-radius:11px;border:1px solid var(--line);background:transparent;
color:var(--ink);font-size:19px;letter-spacing:6px;text-align:center;outline:none}
input[type=password]:focus{border-color:var(--brand);box-shadow:0 0 0 3px rgba(99,102,241,.22)}
button{width:100%;margin-top:14px;padding:11px 14px;border-radius:11px;border:0;background:var(--brand);color:#fff;
font-size:15px;cursor:pointer}
.err{color:var(--bad);font-size:13px;margin-top:10px;min-height:18px}
.foot{margin-top:16px;color:var(--muted);font-size:12px;display:flex;justify-content:space-between;gap:8px}
`;

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function loginPage(inst, err = "") {
  const name = escapeHtml(inst.label || inst.name);
  const instJson = JSON.stringify(inst.name);
  const mode = inst.auth === "pin" ? "a 60-minute session cookie" : "this tab only";
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${name} · PIN</title><style>${CSS}</style></head><body>
<div class="card">
  <h1>${name}</h1>
  <div class="sub">Enter the PIN. The credential is kept in ${mode}.</div>
  <form id="__gw_form" method="post" action="/__login">
    <input type="hidden" name="i" value="${escapeHtml(inst.name)}">
    <input type="password" name="pin" inputmode="numeric" autocomplete="off" autofocus placeholder="PIN">
    <button type="submit">Enter</button>
  </form>
  <div id="__gw_err" class="err">${escapeHtml(err)}</div>
  <div class="foot"><span>tailnet only</span><span>${inst.auth === "pin" ? "session cookie" : "no cookie"}</span></div>
</div>
<script>
(function () {
  var form = document.getElementById("__gw_form");
  var err = document.getElementById("__gw_err");
  form.addEventListener("submit", async function (ev) {
    ev.preventDefault();
    err.textContent = "Verifying...";
    try {
      var r = await fetch("/__login", {
        method: "POST",
        headers: {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        body: new URLSearchParams(new FormData(form)).toString()
      });
      var j = await r.json();
      if (!r.ok || !j.ok) { err.textContent = (j && j.error) || "PIN rejected"; return; }
      if (j.token) {
        sessionStorage.setItem("dsg_" + ${instJson}, j.token);
        location.replace("/?gw=" + encodeURIComponent(j.token));
      } else {
        location.reload();
      }
    } catch (e) { err.textContent = "Network error; retry"; }
  });
})();
</script></body></html>`;
}

function readBody(req, limit = 64 * 1024) {
  return new Promise((resolve, reject) => {
    let n = 0;
    const chunks = [];
    req.on("data", (c) => {
      n += c.length;
      if (n > limit) {
        reject(new Error("body too large"));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

// ------------------------------------------------------------------ 代理
function safeEqualSecret(a, b) {
  const ha = crypto.createHash("sha256").update(String(a)).digest();
  const hb = crypto.createHash("sha256").update(String(b)).digest();
  return crypto.timingSafeEqual(ha, hb);
}

function authOk(inst, req) {
  const mode = inst.auth || "tab";
  if (mode === "basic") {
    const h = req.headers.authorization || "";
    if (!h.startsWith("Basic ")) return false;
    const [user, ...rest] = Buffer.from(h.slice(6), "base64").toString("utf8").split(":");
    const pin = rest.join(":");
    const want = readTrim(PIN_FILE);
    return user === "agent" && pin.length > 0 && safeEqualSecret(pin, want);
  }
  if (mode === "pin") return verifySession(inst.name, parseCookies(req)[cookieName(inst.name)]);
  return tokenValid(inst.name, requestToken(req));
}

function upstreamHeaders(inst, req, forUpgrade = false, publicPath = false) {
  const out = { ...req.headers };
  const hopByHop = new Set([
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
  ]);
  for (const key of Object.keys(out)) {
    const lower = key.toLowerCase();
    if (hopByHop.has(lower) && !(forUpgrade && (lower === "upgrade" || lower === "connection"))) delete out[key];
    if (["x-dsg-token", "authorization", "proxy-authorization", "forwarded", "x-forwarded-for"].includes(lower)) delete out[key];
  }
  delete out.cookie;
  delete out.host;
  delete out.origin;
  delete out.referer;
  delete out["if-none-match"];
  out.host = upstreamAuthority(inst);
  if (!publicPath) out.cookie = stateOf(inst).cookie;
  else delete out.cookie;
  const origin = "http://" + upstreamAuthority(inst);
  if (req.headers.origin) out.origin = origin;
  if (req.headers.referer) out.referer = origin + "/";
  out["accept-encoding"] = "identity";
  return out;
}

function isHtmlResponse(ur) {
  const ct = String(ur.headers["content-type"] || "");
  return ct.includes("text/html");
}

function forwardHeaders(ur) {
  const headers = { ...ur.headers };
  delete headers["set-cookie"];
  delete headers["transfer-encoding"];
  if (headers.location && /^https?:\/\/(127\.0\.0\.1|localhost)/.test(headers.location)) {
    headers.location = headers.location.replace(/^https?:\/\/[^/]+/, "");
  }
  return headers;
}

function proxyHttp(inst, req, res, retry = true, bodyBuf = null, publicPath = false) {
  const u = new URL(inst.upstream);
  const METHOD_WITHOUT_BODY = req.method === "GET" || req.method === "HEAD";

  const attempt = (buf) => {
    const up = http.request(
      {
        host: u.hostname,
        port: u.port || 80,
        method: req.method,
        path: sanitizeUpstreamPath(req, req.__gwPath || "/"),
        headers: upstreamHeaders(inst, req, false, publicPath),
        timeout: 120_000,
      },
      async (ur) => {
        if ((ur.statusCode === 401 || ur.statusCode === 303) && retry) {
          ur.resume();
          try {
            await ensureUpstream(inst, true);
            // Replay with the SAME buffered body. Re-piping the original request
            // stream would send an empty POST on the retry (token rotation race).
            return proxyHttp(inst, req, res, false, buf, publicPath);
          } catch (e) {
            log("re-auth failed", inst.name, e.message);
            if (!res.headersSent) {
              res.writeHead(502, { "content-type": "application/json", "cache-control": "no-store" });
            }
            res.end(JSON.stringify({ error: "upstream re-auth failed" }));
            return;
          }
        }
        const headers = forwardHeaders(ur);
        if (isHtmlResponse(ur)) {
          const chunks = [];
          ur.on("data", (c) => chunks.push(c));
          ur.on("end", () => {
            const body = injectGuard(Buffer.concat(chunks).toString("utf8"), inst);
            const out = Buffer.from(body, "utf8");
            headers["content-length"] = String(out.length);
            headers["cache-control"] = "no-store";
            res.writeHead(ur.statusCode || 200, headers);
            res.end(out);
          });
          return;
        }
        res.writeHead(ur.statusCode || 502, headers);
        ur.pipe(res);
      },
    );
    up.on("timeout", () => up.destroy(new Error("upstream timeout")));
    up.on("error", (e) => {
      log("proxy error", inst.name, e.message);
      if (!res.headersSent) {
        res.writeHead(502, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      }
      res.end(
        retry
          ? ""
          : `<div style="font:15px system-ui;padding:24px"><h3>upstream unreachable</h3><p>${escapeHtml(inst.upstream)}</p>` +
              `<p style="color:#888">${escapeHtml(String(e.message))}</p><p><a href="/">retry</a></p></div>`,
      );
    });
    if (buf) up.end(buf);
    else req.pipe(up);
  };

  if (!METHOD_WITHOUT_BODY && bodyBuf === null) {
    const chunks = [];
    let n = 0;
    req.on("data", (c) => {
      n += c.length;
      if (n > 32 * 1024 * 1024) {
        req.destroy(new Error("request body too large"));
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => attempt(Buffer.concat(chunks)));
    req.on("error", (e) => {
      log("request error", inst.name, e.message);
      if (!res.headersSent) res.writeHead(400, { "content-type": "text/plain" });
      res.end();
    });
  } else {
    attempt(bodyBuf);
  }
}

  const proxyUpgrade = (inst, req, socket, head) => {
    const u = new URL(inst.upstream);
    const conn = net.connect(Number(u.port || 80), u.hostname, () => {
      const lines = [`${req.method} ${sanitizeUpstreamPath(req, req.__gwPath || "/")} HTTP/1.1`];
      const h = upstreamHeaders(inst, req, true);
    if (process.env.GW_DEBUG) log("ws headers", inst.name, Object.keys(h).join(","));
    for (const [k, v] of Object.entries(h)) {
      if (Array.isArray(v)) for (const one of v) lines.push(`${k}: ${one}`);
      else if (v !== undefined) lines.push(`${k}: ${v}`);
    }
    lines.push("", "");
    conn.write(lines.join("\r\n"));
    if (head && head.length) conn.write(head);
    conn.pipe(socket);
    socket.pipe(conn);
  });
  const close = () => {
    conn.destroy();
    socket.destroy();
  };
  conn.on("error", (e) => {
    log("ws error", inst.name, e.message);
    close();
  });
  socket.on("error", close);
  socket.on("close", close);
}

// ------------------------------------------------------------------ 每个实例一个 server
function makeServer(inst) {
  inst.auth = inst.auth || "tab";

  const server = http.createServer(async (req, res) => {
    const pathname = normalizedPathname(req);
    req.__gwPath = pathname;

    if (pathname === "/__invalid") {
      res.writeHead(400, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify({ error: "invalid path" }));
      return;
    }

    if (pathname === "/__health") {
      res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
      const payload = { ok: true, instance: inst.name, auth: inst.auth,
        upstream_auth: stateOf(inst).up ? "ok" : "pending" };
      if (cfg.exposeUpstream === true) payload.upstream = inst.upstream;
      res.end(JSON.stringify(payload));
      return;
    }

    if (pathname === "/__gw.js") {
      res.writeHead(200, {
        "content-type": "application/javascript; charset=utf-8",
        "cache-control": "no-store",
      });
      res.end(guardScript());
      return;
    }

    if (pathname === "/__login") {
      const qs = new URL(req.url, "http://x").searchParams;
      if (req.method === "GET") {
        res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
        res.end(loginPage(inst));
        return;
      }
      const ip = clientIp(req);
      const rs = rateState(ip);
      if (rs.locked) {
        res.writeHead(429, { "content-type": "application/json", "cache-control": "no-store" });
        res.end(JSON.stringify({ ok: false, error: "尝试过多，请 " + rs.wait + " 秒后再试" }));
        return;
      }
      let pin = "";
      let who = qs.get("i") || "";
      try {
        const body = await readBody(req);
        const form = new URLSearchParams(body);
        pin = form.get("pin") || "";
        who = form.get("i") || who;
      } catch {}
      if (inst.name && who && who !== inst.name) {
        res.writeHead(400, { "content-type": "application/json" });
        res.end(JSON.stringify({ ok: false, error: "instance mismatch" }));
        return;
      }
      const want = readTrim(PIN_FILE);
      const ok = pin.length > 0 && safeEqualSecret(pin, want);
      if (!ok) {
        rateFail(ip);
        res.writeHead(401, { "content-type": "application/json", "cache-control": "no-store" });
        res.end(JSON.stringify({ ok: false, error: "PIN 不对" }));
        return;
      }
      attempts.delete(ip);
      if (inst.auth === "pin") {
        const value = signSession(inst.name, 60 * 60_000);
        const secure = cfg.secureCookies === true ? "; Secure" : "";
        res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store",
          "set-cookie": `${cookieName(inst.name)}=${encodeURIComponent(value)}; Path=/; HttpOnly; SameSite=Lax${secure}` });
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      const token = issueToken(inst.name);
      res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify({ ok: true, token }));
      return;
    }

    if (pathname === "/__logout") {
      let tok = requestToken(req);
      if (!tok) {
        try {
          const body = await readBody(req);
          tok = new URLSearchParams(body).get("gw") || "";
        } catch {}
      }
      if (tok) tabTokens.delete(tok);
      if (parseCookies(req)[cookieName(inst.name)]) {
        res.writeHead(204, { "cache-control": "no-store", "set-cookie": `${cookieName(inst.name)}=; Path=/; Max-Age=0` });
        res.end();
        return;
      }
      res.writeHead(204, { "cache-control": "no-store" });
      res.end();
      return;
    }

    // The document root is a gateway-owned login page until authenticated.
    // Static assets are public because browsers cannot attach custom headers to
    // document/script requests. Every other path is authenticated by default.
    if (pathname === "/" && inst.auth !== "basic" && !authOk(inst, req)) {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      res.end(loginPage(inst));
      return;
    }
    if (!isPublicPath(pathname) && !authOk(inst, req)) {
      if (inst.auth === "basic") {
        res.writeHead(401, { "www-authenticate": 'Basic realm="agent"', "cache-control": "no-store" });
        res.end("auth required");
        return;
      }
      res.writeHead(401, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify({ error: "auth required" }));
      return;
    }

    try {
      await ensureUpstream(inst, false);
    } catch (e) {
      log("ensure upstream failed", inst.name, e.message);
      res.writeHead(502, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      res.end(
        `<div style="font:15px system-ui;padding:24px"><h3>upstream unreachable</h3><p>Check the local agent UI and token source.</p>` +
          `<p style="color:#888">${escapeHtml(String(e.message))}</p><p><a href="/">retry</a></p></div>`,
      );
      return;
    }
    proxyHttp(inst, req, res, true, null, isPublicPath(pathname));
  });

  server.on("upgrade", async (req, socket, head) => {
    const pathname = normalizedPathname(req);
    req.__gwPath = pathname;
    if (pathname === "/__invalid" || !authOk(inst, req)) {
      socket.write("HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    try {
      await ensureUpstream(inst, false);
    } catch (e) {
      socket.write("HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    proxyUpgrade(inst, req, socket, head);
  });

  server.on("clientError", (err, socket) => {
    if (socket.writable) socket.end("HTTP/1.1 400 Bad Request\r\n\r\n");
  });

  return server;
}

// ------------------------------------------------------------------ 启动
function validatedBindHost(host) {
  let h = String(host ?? "").trim();
  if (h.startsWith("[") && h.endsWith("]")) h = h.slice(1, -1);
  if (!h || h === "*" || net.isIP(h) === 0) return "";
  // Refuse unspecified addresses explicitly (Node would bind all interfaces).
  if (h === "0.0.0.0" || h === "::" || h === "0:0:0:0:0:0:0:0") return "";
  const v4 = h.startsWith("127.");
  const v6loop = h === "::1";
  const tail4 = /^100\.(\d+)\./.test(h) && Number(RegExp.$1) >= 64 && Number(RegExp.$1) <= 127;
  const tail6 = h.toLowerCase().startsWith("fd7a:115c:a1e0:");
  if (v4 || v6loop || tail4 || tail6) return h;
  if (process.env.GW_ALLOW_NON_TAILNET_BIND === "1") return h;
  return "";
}

const servers = [];
for (const inst of cfg.instances || []) {
  const host = validatedBindHost(inst.listen && inst.listen.host);
  if (!inst.listen || !host) {
    log("FATAL: refusing non-loopback/non-tailnet or unspecified bind address for", inst.name);
    process.exit(2);
  }
  inst.listen.host = host;
  const srv = makeServer(inst);
  srv.listen(inst.listen.port, inst.listen.host, () => {
    log("listening", inst.name, `${inst.listen.host}:${inst.listen.port}`, "->", inst.upstream, "auth=" + inst.auth);
  });
  servers.push(srv);
  ensureUpstream(inst, true).catch((e) => log("initial upstream failed", inst.name, e.message));
}

if (!servers.length) {
  log("no instances configured");
  process.exit(1);
}

// A malformed cookie/URL must not take the whole gateway down, but an unknown
// state after an uncaught exception is worse than a clean restart by the supervisor.
process.on("unhandledRejection", (e) => log("unhandled rejection", String(e && e.message || e)));
process.on("uncaughtException", (e) => {
  log("uncaught exception", String(e && e.message || e));
  setTimeout(() => process.exit(1), 100);
});

const shutdown = () => {
  log("shutting down");
  for (const s of servers) s.close();
  setTimeout(() => process.exit(0), 300);
};
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
