/* Fintech Builders Wallet — frontend sin frameworks.
 * 1) Cognito: registro e inicio de sesion -> devuelve un JWT (IdToken)
 * 2) API Gateway: cada request lleva "Authorization: <IdToken>"
 * 3) API Gateway valida el JWT y recien ahi invoca la Lambda
 */
const CFG = window.WALLET_CONFIG || {};
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const SYM = { BOB: "Bs", USD: "$", USDT: "₮" };
const state = { mode: "login", txType: "income", totalCur: "BOB", wallet: null, cursor: null };

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (amount, cur) => {
  const n = Number(amount);
  return `${SYM[cur] || ""} ${n.toLocaleString("es-BO", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};
const setMsg = (el, text, kind = "") => { el.textContent = text; el.className = `form-msg ${kind}`; };

/* ---------------- Cognito (API publica, sin SDK) ---------------- */
async function cognito(action, body) {
  const res = await fetch(`https://cognito-idp.${CFG.region}.amazonaws.com/`, {
    method: "POST",
    headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": `AWSCognitoIdentityProviderService.${action}` },
    body: JSON.stringify({ ClientId: CFG.userPoolClientId, ...body }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const type = (data.__type || "").split("#").pop();
    const known = {
      UsernameExistsException: "Ya existe una cuenta con ese correo.",
      NotAuthorizedException: "Correo o contraseña incorrectos.",
      InvalidPasswordException: "La contraseña no cumple la política (8+ caracteres, minúsculas y números).",
      InvalidParameterException: "Revisa el correo y la contraseña.",
      TooManyRequestsException: "Demasiados intentos, espera un momento.",
    };
    throw new Error(known[type] || data.message || "Error de autenticación");
  }
  return data;
}

const session = {
  get() { try { return JSON.parse(sessionStorage.getItem("wallet.session")); } catch { return null; } },
  save(auth, email) {
    const prev = this.get() || {};
    sessionStorage.setItem("wallet.session", JSON.stringify({
      idToken: auth.IdToken,
      refreshToken: auth.RefreshToken || prev.refreshToken,
      expiresAt: Date.now() + (auth.ExpiresIn - 60) * 1000,
      email: email || prev.email,
    }));
  },
  clear() { sessionStorage.removeItem("wallet.session"); },
};

async function login(email, password) {
  const r = await cognito("InitiateAuth", { AuthFlow: "USER_PASSWORD_AUTH", AuthParameters: { USERNAME: email, PASSWORD: password } });
  session.save(r.AuthenticationResult, email);
}

async function idToken() {
  const s = session.get();
  if (!s) throw new Error("Sin sesión");
  if (Date.now() < s.expiresAt) return s.idToken;
  const r = await cognito("InitiateAuth", { AuthFlow: "REFRESH_TOKEN_AUTH", AuthParameters: { REFRESH_TOKEN: s.refreshToken } });
  session.save(r.AuthenticationResult);
  return session.get().idToken;
}

/* ---------------- API ---------------- */
async function api(method, path, body, extraHeaders = {}) {
  const t0 = performance.now();
  const res = await fetch(CFG.apiUrl + path, {
    method,
    headers: { Authorization: await idToken(), "Content-Type": "application/json", ...extraHeaders },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  trace(method, path, res.status, performance.now() - t0, extraHeaders["Idempotency-Key"]);
  if (res.status === 401) { logout(); throw new Error("Sesión expirada"); }
  if (!res.ok) throw new Error(data.message || `Error ${res.status}`);
  return data;
}

function trace(method, path, status, ms, idem) {
  const li = document.createElement("li");
  li.innerHTML = `<span class="m">${esc(method)}</span><span>${esc(path)}${idem ? ' <span class="ms">⟲idem</span>' : ""}</span>` +
    `<span class="s${String(status)[0]}">${status}</span><span class="ms">${Math.round(ms)} ms</span>`;
  $("#trace-list").prepend(li);
}

/* ---------------- Render ---------------- */
function renderWallet(w) {
  state.wallet = w;
  $("#user-email").textContent = w.user.email;
  const other = state.totalCur === "BOB" ? "USD" : "BOB";
  $("#total-main").textContent = fmt(w.totalValue[state.totalCur], state.totalCur);
  $("#total-alt").textContent = `≈ ${fmt(w.totalValue[other], other)} · valorizado a tasa media`;

  const prev = Object.fromEntries($$(".balance").map((el) => [el.dataset.cur, el.dataset.amount]));
  $("#balances").innerHTML = w.balances.map((b) => `
    <article class="balance" data-cur="${b.currency}" data-amount="${b.amount}">
      <div class="cur"><span>${esc(b.name)}</span><span>${b.currency}</span></div>
      <div class="amt"><small>${esc(b.symbol)}</small>${Number(b.amount).toLocaleString("es-BO", { minimumFractionDigits: 2 })}</div>
    </article>`).join("");
  $$(".balance").forEach((el) => { if (prev[el.dataset.cur] && prev[el.dataset.cur] !== el.dataset.amount) el.classList.add("flash"); });

  $("#month-label").textContent = new Date(`${w.month}-15`).toLocaleDateString("es-BO", { month: "long", year: "numeric" });
  $("#summary").innerHTML = Object.entries(w.monthSummary).map(([cur, s]) => `
    <div class="sum"><h3>${cur}</h3>
      <p><span class="muted">Ingresos</span><span>${fmt(s.income.amount, cur)}</span></p>
      <p><span class="muted">Gastos</span><span>${fmt(s.expense.amount, cur)}</span></p>
      <p><strong>Neto</strong><strong>${fmt(s.net.amount, cur)}</strong></p>
    </div>`).join("");

  renderRates(w.rates, w.user.isAdmin);
}

function renderRates(cfg, isAdmin) {
  const f = $("#rates-form");
  f.BOB.value = cfg.rates.BOB; f.USDT.value = cfg.rates.USDT; f.spreadBps.value = cfg.spreadBps;
  [...f.elements].forEach((el) => { if (el.tagName === "INPUT") el.readOnly = !isAdmin; });
  $$(".admin-only").forEach((el) => (el.hidden = !isAdmin));
  const when = cfg.updatedAt ? new Date(cfg.updatedAt).toLocaleString("es-BO") : "valores por defecto";
  $("#rates-meta").textContent = `${(cfg.spreadBps / 100).toFixed(2)}% comisión · ${when}${isAdmin ? "" : " · solo lectura"}`;
}

function txRow(t) {
  const when = new Date(t.createdAt).toLocaleString("es-BO", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  if (t.type === "CONVERSION") {
    return `<li><span class="icon">⇄</span>
      <span class="what"><strong>Conversión ${t.currency} → ${t.to.currency}</strong><span>${when} · tasa ${esc(t.rate)} · comisión ${fmt(t.fee.amount, t.fee.currency)}</span></span>
      <span class="val">${fmt(t.to.amount, t.to.currency)}<span>−${fmt(t.amount, t.currency)}</span></span></li>`;
  }
  const inc = t.type === "INCOME";
  return `<li><span class="icon ${inc ? "in" : "out"}">${inc ? "↓" : "↑"}</span>
    <span class="what"><strong>${esc(t.category || "General")}</strong><span>${when}${t.note ? " · " + esc(t.note) : ""}</span></span>
    <span class="val ${inc ? "in" : "out"}">${inc ? "+" : "−"}${fmt(t.amount, t.currency)}</span></li>`;
}

async function loadHistory(append = false) {
  const cur = $("#history-filter").value;
  const qs = new URLSearchParams({ limit: "10" });
  if (cur) qs.set("currency", cur);
  if (append && state.cursor) qs.set("cursor", state.cursor);
  const r = await api("GET", `/transactions?${qs}`);
  state.cursor = r.nextCursor;
  const html = r.items.map(txRow).join("");
  $("#history").innerHTML = append ? $("#history").innerHTML + html
    : html || '<li><span class="empty">Aún no hay movimientos. Registra tu primer ingreso.</span></li>';
  $("#more").hidden = !r.nextCursor;
}

async function refresh() {
  const [w] = await Promise.all([api("GET", "/wallet"), loadHistory()]);
  renderWallet(w);
}

/* ---------------- Vistas ---------------- */
function showApp() { $("#auth-view").hidden = true; $("#app-view").hidden = false; refresh().catch((e) => alert(e.message)); }
function showAuth() { $("#app-view").hidden = true; $("#auth-view").hidden = false; }
function logout() { session.clear(); showAuth(); }

async function withBusy(form, fn) {
  const btn = form.querySelector("[type=submit]");
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}

/* ---------------- Eventos ---------------- */
$$(".tab").forEach((tab) => tab.addEventListener("click", () => {
  state.mode = tab.dataset.mode;
  $$(".tab").forEach((t) => { t.classList.toggle("active", t === tab); t.setAttribute("aria-selected", t === tab); });
  $("#auth-submit").textContent = state.mode === "login" ? "Ingresar" : "Crear cuenta";
  $("#auth-form").password.autocomplete = state.mode === "login" ? "current-password" : "new-password";
  setMsg($("#auth-msg"), "");
}));

$("#auth-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, email = f.email.value.trim(), password = f.password.value;
  withBusy(f, async () => {
    try {
      if (state.mode === "signup") {
        await cognito("SignUp", { Username: email, Password: password, UserAttributes: [{ Name: "email", Value: email }] });
      }
      await login(email, password);
      f.reset();
      showApp();
    } catch (err) { setMsg($("#auth-msg"), err.message, "error"); }
  });
});

$("#logout").addEventListener("click", logout);
$("#toggle-trace").addEventListener("click", (e) => {
  const on = $("#trace").hidden;
  $("#trace").hidden = !on;
  e.target.setAttribute("aria-pressed", on);
});

$$("[data-total]").forEach((b) => b.addEventListener("click", () => {
  state.totalCur = b.dataset.total;
  $$("[data-total]").forEach((x) => x.classList.toggle("active", x === b));
  if (state.wallet) renderWallet(state.wallet);
}));

$$("[data-type]").forEach((b) => b.addEventListener("click", () => {
  state.txType = b.dataset.type;
  $$("[data-type]").forEach((x) => x.classList.toggle("active", x === b));
}));

$("#tx-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, msg = $("#tx-msg");
  withBusy(f, async () => {
    try {
      // Una llave por intento: si la red falla y reintentamos, el backend no duplica el movimiento.
      await api("POST", "/transactions", {
        type: state.txType, currency: f.currency.value, amount: f.amount.value.replace(",", "."),
        category: f.category.value, note: f.note.value,
      }, { "Idempotency-Key": crypto.randomUUID() });
      setMsg(msg, state.txType === "income" ? "Ingreso registrado." : "Gasto registrado.", "ok");
      f.amount.value = ""; f.note.value = "";
      await refresh();
    } catch (err) { setMsg(msg, err.message, "error"); }
  });
});

let quoteTimer;
function convBody() {
  const f = $("#conv-form");
  return { from: f.from.value, to: f.to.value, amount: f.amount.value.replace(",", ".") };
}
async function updateQuote() {
  const b = convBody(), box = $("#quote");
  if (!b.amount || Number(b.amount) <= 0) { box.innerHTML = '<p class="muted">Escribe un monto para cotizar.</p>'; return; }
  if (b.from === b.to) { box.innerHTML = '<p class="muted">Elige dos monedas distintas.</p>'; return; }
  try {
    const q = await api("POST", "/conversions/quote", b);
    box.innerHTML = `<p class="muted">Recibes</p><p class="get">${fmt(q.to.amount, q.to.currency)}</p>
      <p class="meta">1 ${q.from.currency} = ${q.rate} ${q.to.currency} · comisión ${fmt(q.fee.amount, q.fee.currency)} (${(q.spreadBps / 100).toFixed(2)}%)</p>`;
  } catch (err) { box.innerHTML = `<p class="form-msg error">${esc(err.message)}</p>`; }
}
["input", "change"].forEach((ev) => $("#conv-form").addEventListener(ev, () => { clearTimeout(quoteTimer); quoteTimer = setTimeout(updateQuote, 350); }));
$("#swap").addEventListener("click", () => {
  const f = $("#conv-form"); [f.from.value, f.to.value] = [f.to.value, f.from.value]; updateQuote();
});
$("#conv-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, msg = $("#conv-msg");
  withBusy(f, async () => {
    try {
      const r = await api("POST", "/conversions", convBody(), { "Idempotency-Key": crypto.randomUUID() });
      setMsg(msg, `Listo: recibiste ${fmt(r.quote.to.amount, r.quote.to.currency)}.`, "ok");
      f.amount.value = ""; updateQuote();
      await refresh();
    } catch (err) { setMsg(msg, err.message, "error"); }
  });
});

$("#history-filter").addEventListener("change", () => loadHistory().catch((e) => alert(e.message)));
$("#more").addEventListener("click", () => loadHistory(true).catch((e) => alert(e.message)));

$("#rates-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, msg = $("#rates-msg");
  withBusy(f, async () => {
    try {
      await api("PUT", "/rates", { rates: { BOB: f.BOB.value, USDT: f.USDT.value }, spreadBps: Number(f.spreadBps.value) });
      setMsg(msg, "Tasas actualizadas.", "ok");
      await refresh(); updateQuote();
    } catch (err) { setMsg(msg, err.message, "error"); }
  });
});

/* ---------------- Inicio ---------------- */
if (!CFG.apiUrl) {
  document.body.innerHTML = '<p style="padding:2rem">Falta <code>config.js</code>. Ejecuta <code>scripts/deploy</code> o copia <code>config.example.js</code>.</p>';
} else if (session.get()) { showApp(); } else { showAuth(); }
