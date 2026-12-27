// Twiggy Genie web app: streaming chat with a visible tool trace, live cart and live order tracking.
"use strict";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const SUGGESTIONS = [
  "Something spicy under ₹300 that arrives in 30 minutes, no peanuts",
  "Chicken biryani for two",
  "A dessert under ₹150",
  "Kuch light chahiye, 250 ke andar",
  "My usual",
  "Where is my order?",
];

const UNREACHABLE = "Can't reach Twiggy right now. Please try again.";

const $ = (sel) => document.querySelector(sel);
const state = {
  token: localStorage.getItem("twiggy_token"),
  profile: null,
  sessionId: localStorage.getItem("twiggy_chat"),
  saved: 0, // messages the server has stored for this chat
  busy: false,
  cartBusy: false,
  cartClicks: new Map(), // dish id → its + and − clicks that no request has taken yet
  cart: null,
  speak: false,
  orderStream: null,
  chatStream: null,
  mic: null,
};

// ------------------------------------------------------------------ helpers
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  const owner = state.token;
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...opts, headers }).catch(() => null);
  const body = res?.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (owner === state.token && owner && res?.status === 401) sessionEnded(); // clears state.token
  if (owner !== state.token) return new Promise(() => {}); // it was for a user who has logged out: show it to nobody
  if (!res) throw new Error(UNREACHABLE);
  if (!res.ok) {
    throw Object.assign(new Error(body?.message || `Request failed (${res.status})`), { status: res.status });
  }
  return body;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Tiny markdown: **bold**, bullet lines, line breaks. Input is escaped first.
function md(text) {
  const lines = esc(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").split("\n");
  let html = "", inList = false;
  for (const line of lines) {
    const bullet = line.match(/^\s*[•\-]\s+(.*)$/);
    if (bullet) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${bullet[1]}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      if (line.trim()) html += `<div>${line}</div>`;
    }
  }
  return html + (inList ? "</ul>" : "");
}

const rupees = (n) => `₹${Number(n).toLocaleString("en-IN")}`;
const statusLabel = (s) => s.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

async function* sse(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read().catch(() => ({ done: true })); // callers handle a stream that ends early
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const data = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("");
      if (data) { try { yield JSON.parse(data); } catch { /* ignore keep-alives */ } }
    }
  }
}

function fillSelects() {
  for (const sel of [$("#signupCity"), $("#profileCity")]) {
    sel.innerHTML = CITIES.map((c) => `<option>${c}</option>`).join("");
  }
  document.querySelectorAll("[data-allergens]").forEach((box) => {
    box.innerHTML = ALLERGENS.map((a) =>
      `<label><input type="checkbox" name="allergens" value="${a}"> ${a.replace("_", " ")}</label>`).join("");
  });
}

// ------------------------------------------------------------------ auth
function showAuth() {
  $("#authError").textContent = "";
  $("#offline").hidden = true;
  $("#authView").hidden = false;
  $("#appView").hidden = true;
  $("#topActions").hidden = true;
}

async function showApp() {
  try {
    state.profile = await api("/api/me");
  } catch (err) {
    if (!state.token) return;
    $("#offline").hidden = false;
    setTimeout(showApp, 3000); // the server is restarting; the login is still good
    return;
  }
  $("#offline").hidden = true;
  $("#authView").hidden = true;
  $("#appView").hidden = false;
  $("#topActions").hidden = false;
  renderProfileChip();
  renderSuggestions();
  await refreshCart();
  await restoreChat();
  const orders = await api("/api/orders").catch(() => ({ orders: [] }));
  const live = orders.orders.find((o) => !["DELIVERED", "CANCELLED"].includes(o.status));
  if (live) watchOrder(live.order_id);
  $("#input").focus();
}

function renderProfileChip() {
  const p = state.profile;
  const diet = { veg: "Veg", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" }[p.diet];
  const al = p.allergens.length ? ` · no ${p.allergens.join(", ").replace(/_/g, " ")}` : "";
  $("#profileChip").textContent = `${p.city} · ${diet}${al} · budget ${rupees(p.budget)}`;
}

function formJson(form) {
  const data = Object.fromEntries(new FormData(form).entries());
  data.allergens = [...form.querySelectorAll('input[name="allergens"]:checked')].map((i) => i.value);
  if (data.budget) data.budget = Number(data.budget);
  return data;
}

function logout() {
  api("/api/auth/logout", { method: "POST" }).catch(() => {});
  if (localStorage.getItem("twiggy_token") === state.token) { // another tab may have logged in as someone else
    localStorage.removeItem("twiggy_token");
    localStorage.removeItem("twiggy_chat");
  }
  state.token = null;
  sessionStorage.removeItem("twiggy_sent");
  state.sessionId = null;
  state.saved = 0;
  // A request cut off by this logout never settles, so its own cleanup won't run.
  state.cartBusy = $("#btnCancelOrder").disabled = false;
  state.cartClicks.clear();
  state.cart = null;
  // The next person to log in on this device must not see this user's order, cart, token or form values.
  if (state.orderStream) state.orderStream.abort();
  state.orderStream = null;
  if (state.chatStream) state.chatStream.abort();
  if (state.mic) state.mic.abort();
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  $("#messages").innerHTML = "";
  $("#cartBody").innerHTML = "";
  $("#cartRestaurant").textContent = "";
  $("#orderPanel").hidden = true;
  $("#mcpConfig").textContent = "";
  $("#mcpConfig").hidden = $("#btnCopyMcp").hidden = true;
  $("#groupLink").value = "";
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  document.querySelectorAll("form").forEach((f) => f.reset());
  $("#limitNote").hidden = true;
  showAuth();
}

function sessionEnded() {
  logout();
  $("#authError").textContent = "Your session ended. Log in again.";
}

// ------------------------------------------------------------------ chat rendering
function nearBottom() {
  const box = $("#messages");
  return box.scrollHeight - box.scrollTop - box.clientHeight < 40;
}

function addEl(cls, html, scroll = true) {
  const el = document.createElement("div");
  el.className = cls;
  el.innerHTML = html;
  const box = $("#messages");
  box.appendChild(el);
  // Not scrollIntoView, which also moves the page. Smooth scrolling stands still in a background tab.
  if (scroll) box.scrollTo({ top: box.scrollHeight, behavior: document.hidden ? "instant" : "smooth" });
  return el;
}

function addUser(text) { return addEl("msg user", esc(text)); }

// Item total, then delivery fee, platform fee and GST; orders placed before fees existed have no charges.
function chargeLines(c, cls) {
  if (!c) return "";
  return [["Items", c.item_total], ["Delivery fee", c.delivery_fee], ["Platform fee", c.platform_fee], ["GST", c.gst]]
    .map(([k, v]) => `<div class="${cls} fee"><span>${k}</span><span>${rupees(v)}</span></div>`).join("");
}
function payable(x) { return x.charges ? x.charges.payable : x.total; }

function previewCard(p) {
  const lines = p.items.map((i) =>
    `<div class="line"><span><span class="dot ${i.veg_type}"></span> ${i.quantity} × ${esc(i.name)}</span><span>${rupees(i.line_total)}</span></div>`).join("");
  const warn = p.requires_second_confirmation
    ? `<div class="warnbox">${esc(p.second_confirmation_reasons.join(" "))} Genie will ask once more after your yes.</div>` : "";
  const el = addEl("card", `<h3>Order preview · ${esc(p.restaurant_name)}</h3>${lines}${chargeLines(p.charges, "line")}
    <div class="line total"><span>To pay · ~${p.eta_minutes} min</span><span>${rupees(payable(p))}</span></div>
    <div class="small muted">Deliver to ${esc(p.delivery_address.line)} · preview valid ${Math.round(p.expires_in_seconds / 60)} min</div>${warn}
    <div class="buttons"><button class="primary" data-say="yes">Yes, place it</button><button class="ghost" data-change>Change</button></div>`);
  return el;
}

// Once the cart changes or an order is placed, "Yes" on an older card would confirm something else.
function retirePreviews() {
  document.querySelectorAll("#messages .card .buttons").forEach((b) => b.remove());
}

function orderCard(o) {
  addEl("card", `<h3>Order ${esc(o.order_id)}</h3>
    <div class="line"><span>${esc(o.restaurant_name)}</span><span>${rupees(payable(o))}</span></div>
    <div class="small muted">${statusLabel(o.status)} · about ${o.minutes_remaining} min to go</div>`);
}

function toolEl(trace, ev) {
  const d = document.createElement("details");
  d.className = "tool";
  d.dataset.id = ev.id;
  d.innerHTML = `<summary><span class="name">${esc(ev.name)}</span><span class="res">running…</span></summary>
    <pre>${esc(JSON.stringify(ev.args, null, 1))}</pre>`;
  trace.appendChild(d);
}

/** Symbols, order ids and brackets are fine on screen and noise when read aloud. */
function spoken(text) {
  return text
    .replace(/\s*\bord_[\w-]+/g, "")
    .replace(/\*\*|[•"]|\p{Extended_Pictographic}\uFE0F?/gu, "")
    .replace(/ × /g, " ")
    .replace(/ \(([^)]*)\)/g, ", $1")
    .replace(/: ₹/g, ", ₹")
    .replace(/₹([\d,]*\d)/g, "$1 rupees")
    .replace(/(\d)\/5\b/g, "$1 out of 5")
    .replace(/ \+ /g, ", ")
    .replace(/\bmin\b/g, "minutes")
    .replace(/([^.!?:,\s])[ \t]*\n+/g, "$1. ")
    .replace(/\s+/g, " ")
    .trim();
}

function speak(text) {
  if (!state.speak || !("speechSynthesis" in window)) return;
  const u = new SpeechSynthesisUtterance(spoken(text));
  u.lang = "en-IN";
  speechSynthesis.cancel();
  speechSynthesis.speak(u);
}

// ------------------------------------------------------------------ send a message
async function send(text) {
  text = text.trim();
  if (!text || state.busy) return;
  if (text.length > $("#input").maxLength) { $("#limitNote").hidden = false; return; } // speech can exceed maxlength
  state.busy = true;
  $("#btnSend").disabled = true;
  addUser(text);
  if ($("#input").value.trim() === text) { // a button's text must not erase a typed draft
    $("#input").value = "";
    $("#limitNote").hidden = true;
  }
  sessionStorage.setItem("twiggy_sent", JSON.stringify({ text, saved: state.saved }));
  $("#messages").setAttribute("aria-busy", "true"); // screen readers read the finished reply, not every token
  const trace = addEl("trace", "");
  let bubble = null, reply = "", finished = false;
  const endBubble = () => { bubble?.classList.remove("cursor"); bubble = null; reply = ""; };
  const stream = state.chatStream = new AbortController(); // aborted by logout()

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
      signal: stream.signal,
    }).catch(() => {
      if (!state.leaving) sessionStorage.removeItem("twiggy_sent"); // the server never got it; a reload cuts it off too
      throw new Error(UNREACHABLE);
    });
    if (!res.ok) {
      sessionStorage.removeItem("twiggy_sent");
      if (res.status === 401) return sessionEnded();
      throw new Error((await res.json().catch(() => ({}))).message || `Chat failed (${res.status})`);
    }
    for await (const ev of sse(res)) {
      if (stream.signal.aborted) return; // events already read belong to the user who logged out
      switch (ev.type) {
        case "session":
          state.sessionId = ev.session_id;
          localStorage.setItem("twiggy_chat", ev.session_id);
          break;
        case "tool_call":
          toolEl(trace, ev);
          break;
        case "tool_result": {
          const el = trace.querySelector(`[data-id="${ev.id}"]`);
          if (el) {
            el.querySelector(".res").textContent = `→ ${ev.summary}${ev.ms ? ` · ${ev.ms} ms` : ""}`;
            if (!ev.ok) el.classList.add(ev.blocked ? "blocked" : "err");
          }
          break;
        }
        case "guardrail":
          addEl("notice", `🛡️ ${esc(ev.message)}`);
          break;
        case "notice":
        case "error":
          endBubble(); // text after this belongs below it
          addEl("notice warn", esc(ev.message));
          break;
        case "text": {
          const box = $("#messages");
          const follow = !bubble || nearBottom(); // not if the user scrolled up
          if (!bubble) bubble = addEl("msg bot cursor", "");
          reply += ev.delta;
          bubble.innerHTML = md(reply);
          if (follow) box.scrollTop = box.scrollHeight;
          break;
        }
        case "cart":
          cartChanged(ev.cart);
          break;
        case "preview":
          retirePreviews();
          endBubble();
          previewCard(ev.preview);
          break;
        case "order":
          if (ev.order.status === "PLACED") { orderCard(ev.order); watchOrder(ev.order.order_id); }
          else if (["DELIVERED", "CANCELLED"].includes(ev.order.status)) renderOrder(ev.order);
          else watchOrder(ev.order.order_id);
          break;
        case "done":
          finished = true;
          if (ev.outcome !== "error") state.saved += 2;
          sessionStorage.removeItem("twiggy_sent");
          if (bubble) bubble.classList.remove("cursor");
          if (ev.reply) speak(ev.reply);
          trace.title = `${ev.tool_calls} tool calls · ${ev.latency_ms} ms · ${ev.mode} mode`;
          break;
      }
    }
    if (!finished) throw new Error("The connection dropped before Genie finished. Check your cart, then send that again.");
  } catch (err) {
    if (stream.signal.aborted) return;
    addEl("notice warn", esc(err.message));
    if (!$("#input").value) $("#input").value = text;
  } finally {
    if (bubble) bubble.classList.remove("cursor");
    $("#messages").removeAttribute("aria-busy");
    if (!trace.children.length) trace.remove();
    state.busy = false;
    $("#btnSend").disabled = false;
    $("#input").focus();
  }
}

// The count tells a repeated "yes" from the one before it. The server keeps 20 messages, so from there only the text can.
const isSaved = (h, sent) => h.messages.filter((m) => m.role === "user").pop()?.content === sent.text
  && (h.messages.length > sent.saved || sent.saved >= 20);

// The page was reloaded during a reply. The server finishes that turn before saving it, so wait for it to appear.
async function restoreCutOff(sent) {
  const owner = state.token;
  const question = addUser(sent.text);
  const waiting = addEl("trace", "");
  let reply = "";
  for (let i = 0; state.sessionId && !reply && i < 15; i++) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const h = await api(`/api/chat/${state.sessionId}`).catch(() => null);
    if (owner !== state.token || question !== [...document.querySelectorAll("#messages .msg.user")].pop()) { // logged out, or a new message was sent
      waiting.remove();
      return;
    }
    if (h && isSaved(h, sent)) { reply = h.messages.at(-1).content; state.saved = h.messages.length; }
  }
  waiting.remove();
  sessionStorage.removeItem("twiggy_sent");
  if (reply) { addEl("msg bot", md(reply)); refreshCart(); }
  else addEl("notice warn", "The page reloaded before Genie answered. Check your cart, then send that again if you need to.");
}

async function restoreChat() {
  if ($("#messages").children.length) return;
  let sent = JSON.parse(sessionStorage.getItem("twiggy_sent"));
  if (state.sessionId) {
    try {
      const h = await api(`/api/chat/${state.sessionId}`);
      state.saved = h.messages.length;
      if (sent && isSaved(h, sent)) { sessionStorage.removeItem("twiggy_sent"); sent = null; }
      for (const m of h.messages) {
        if (m.role === "user") addUser(m.content);
        else if (m.content) addEl("msg bot", md(m.content));
      }
    } catch (err) {
      if (!state.token) return;
      if (err.status !== 404) {
        addEl("notice warn", "Can't load your earlier messages right now. Reload the page to try again.");
        return;
      }
      state.sessionId = null;
      localStorage.removeItem("twiggy_chat");
    }
  }
  if (sent) await restoreCutOff(sent);
  if (!$("#messages").children.length) {
    addEl("msg bot", md(`Hi${state.profile.name ? " " + state.profile.name.split(" ")[0] : ""}! I'm **Genie**. Tell me what you feel like eating and I'll find something that fits your diet, allergies and budget. I'll always show you the cart before ordering.`));
  }
}

function renderSuggestions() {
  $("#suggestions").innerHTML = SUGGESTIONS.map((s) => `<button type="button" data-say="${esc(s)}">${esc(s)}</button>`).join("");
}

// ------------------------------------------------------------------ cart panel
let cartChanges = 0;
async function refreshCart() {
  const before = cartChanges;
  try {
    const cart = await api("/api/cart");
    if (before === cartChanges) renderCart(cart); // otherwise this answer is older than the cart on screen
  } catch { /* ignore */ }
}

async function sendCartClicks() {
  if (state.cartBusy) return; // the loop below also reaches clicks added while it runs
  state.cartBusy = true;
  for (const [dish, steps] of state.cartClicks) {
    try {
      // A friend may have changed the cart, so count from the server's quantity.
      const cart = await api("/api/cart").finally(() => state.cartClicks.delete(dish));
      const line = cart.items.find((i) => i.dish_id === dish);
      const quantity = steps.reduce((n, step) => Math.max(0, n + step), line?.quantity || 0);
      if (line) cartChanged(await api(`/api/cart/items/${dish}`, { method: "PUT", body: JSON.stringify({ quantity }) }));
      else if (quantity) cartChanged(await api("/api/cart/items", { method: "POST", body: JSON.stringify({ dish_id: dish, quantity }) }));
      else renderCart(cart);
    } catch (err) { addEl("notice warn", esc(err.message)); }
  }
  state.cartBusy = false;
}

function cartChanged(cart) {
  cartChanges++;
  retirePreviews();
  renderCart(cart);
}

let shownCart = "";
function renderCart(cart) {
  state.cart = cart;
  if ($("#cartBody button:active")) { // replacing a button between press and release loses the click
    setTimeout(() => { if (state.cart === cart) renderCart(cart); }, 50);
    return;
  }
  const key = JSON.stringify(cart);
  if (key === shownCart && $("#cartBody").children.length) return; // the poll must not steal keyboard focus
  shownCart = key;
  const focused = document.activeElement?.closest?.("[data-qty]");
  const focus = focused && { dish: focused.dataset.qty, step: focused.dataset.step };
  $("#cartRestaurant").textContent = cart.restaurant_name || "";
  if (!cart.items.length) {
    $("#cartBody").innerHTML = `<p class="empty">Empty. Ask Genie for something.</p>`;
    return;
  }
  const lines = cart.items.map((i) => `
    <div class="cart-line">
      <span class="dot ${i.veg_type}" title="${i.veg_type}"></span>
      <span>${esc(i.name)}<br><span class="small muted">${rupees(i.unit_price)} · spice ${i.spice_level}/5${i.added_by ? ` · added by ${esc(i.added_by)}` : ""}</span></span>
      <span class="qty">
        <button aria-label="One less" data-qty="${i.dish_id}" data-step="-1">−</button>
        <span>${i.quantity}</span>
        <button aria-label="One more" data-qty="${i.dish_id}" data-step="1">+</button>
      </span>
    </div>`).join("");
  const warns = cart.warnings.map((w) => `<div class="warn-line">${esc(w)}</div>`).join("");
  $("#cartBody").innerHTML = `${lines}
    ${chargeLines(cart.charges, "cart-fee")}
    <div class="cart-total"><span>To pay${cart.eta_minutes ? ` · ~${cart.eta_minutes} min` : ""}</span><span>${rupees(payable(cart))}</span></div>
    ${warns}
    <p class="small muted">Say “yes” to Genie's preview to order. Changing the cart here makes Genie preview again.</p>`;
  if (focus) $("#cartBody").querySelector(`[data-qty="${focus.dish}"][data-step="${focus.step}"]`)?.focus();
}

// ------------------------------------------------------------------ live order tracking (SSE)
function renderOrder(o) {
  $("#orderPanel").hidden = false;
  $("#orderId").textContent = o.order_id;
  const reached = new Set(o.timeline.map((t) => t.status));
  const steps = o.status === "CANCELLED" ? [...STEPS.filter((s) => reached.has(s)), "CANCELLED"] : STEPS;
  $("#orderSteps").innerHTML = steps.map((s) => {
    const cls = s === "CANCELLED" ? "cancel done" : s === o.status && s !== "DELIVERED" ? "now" : reached.has(s) ? "done" : "";
    return `<li class="${cls}">${statusLabel(s)}</li>`;
  }).join("");
  $("#orderEta").textContent = o.status === "DELIVERED" ? "Delivered. Enjoy your meal!"
    : o.status === "CANCELLED" ? "This order was cancelled."
    : `${o.restaurant_name} · about ${o.minutes_remaining} min to go`;
  $("#btnCancelOrder").hidden = !o.can_cancel;
  $("#btnCancelOrder").dataset.order = o.order_id;
}

async function watchOrder(orderId) {
  if (state.orderStream) state.orderStream.abort();
  const ctrl = new AbortController();
  state.orderStream = ctrl;
  let last = null;
  // The server or a proxy can close a long stream, so reconnect until the order is finished.
  while (!ctrl.signal.aborted && !["DELIVERED", "CANCELLED"].includes(last)) {
    try {
      const res = await fetch(`/api/orders/${orderId}/stream`, {
        headers: { Authorization: `Bearer ${state.token}` }, signal: ctrl.signal,
      });
      if (res.status >= 400 && res.status < 500) return;
      for await (const o of sse(res)) {
        renderOrder(o);
        if (last && o.status !== last) {
          addEl("notice", `📦 Order ${esc(o.order_id)}: ${statusLabel(o.status)}${o.minutes_remaining ? ` · ~${o.minutes_remaining} min` : ""}`, nearBottom());
        }
        last = o.status;
      }
    } catch { /* aborted or dropped */ }
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}

// ------------------------------------------------------------------ voice input
function setupMic() {
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const btn = $("#btnMic");
  if (!Rec) { btn.disabled = true; btn.title = "Voice input is not supported in this browser"; return; }
  const rec = state.mic = new Rec();
  rec.lang = "en-IN";
  rec.interimResults = true;
  // Chrome drops a lone "yes" in its default mode. Android marks unfinished text as final in this one, so not there.
  rec.continuous = /Chrome\//.test(navigator.userAgent) && !/Android/.test(navigator.userAgent);
  let sent = false;
  let speaker = null; // the login the mic was opened in
  let answered = false; // a result or an error; Chrome can also stop after a short word with neither
  let silence = 0;
  const stopOnSilence = () => { clearTimeout(silence); silence = setTimeout(() => rec.stop(), 8000); };
  const notHeard = () => addEl("notice warn", "I didn't catch that. Tap the mic and try again, or type it.");
  rec.onresult = (e) => {
    if (sent || speaker !== state.token) return;
    answered = true;
    stopOnSilence();
    const text = [...e.results].map((r) => r[0].transcript).join(" ");
    $("#input").value = text;
    if (e.results[e.results.length - 1].isFinal) { sent = true; rec.abort(); send(text); }
  };
  let live = false;
  const setLive = (on) => { live = on; btn.classList.toggle("live", on); btn.setAttribute("aria-pressed", String(on)); };
  rec.onend = () => { clearTimeout(silence); setLive(false); if (!answered && speaker === state.token) notHeard(); };
  rec.onerror = (e) => {
    answered = true;
    if (e.error === "not-allowed" || e.error === "service-not-allowed") addEl("notice warn", "Allow the microphone for this site to speak your order.");
    else if (e.error === "network") addEl("notice warn", "Speech recognition needs an internet connection. Try again or type it.");
    else if (e.error !== "aborted") notHeard();
  };
  btn.addEventListener("click", () => {
    if (live) { answered = true; rec.stop(); return; }
    if ("speechSynthesis" in window) speechSynthesis.cancel(); // don't transcribe Genie's own voice
    setLive(true);
    answered = sent = false;
    speaker = state.token;
    rec.start();
    stopOnSilence();
  });
}

// ------------------------------------------------------------------ wire up
function wire() {
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("active", x === t); x.setAttribute("aria-selected", String(x === t)); });
    $("#loginForm").hidden = t.dataset.tab !== "login";
    $("#signupForm").hidden = t.dataset.tab !== "signup";
    $("#authError").textContent = "";
  }));

  $("#loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/auth/login", { method: "POST", body: JSON.stringify(formJson(e.target)) });
      state.token = r.token; localStorage.setItem("twiggy_token", r.token);
      showApp();
    } catch (err) { $("#authError").textContent = err.message; }
  });

  $("#btnDemo").addEventListener("click", () => {
    document.querySelector('[data-tab="login"]').click();
    $("#loginForm").email.value = "demo.veg@twiggy.example";
    $("#loginForm").password.value = "twiggy-demo-2026";
    $("#loginForm").requestSubmit();
  });

  $("#signupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const r = await api("/api/auth/signup", { method: "POST", body: JSON.stringify(formJson(e.target)) });
      state.token = r.token; localStorage.setItem("twiggy_token", r.token);
      showApp();
    } catch (err) { $("#authError").textContent = err.message; } finally { btn.disabled = false; }
  });

  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); send($("#input").value); });
  $("#input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("#input").value); }
  });
  $("#input").addEventListener("input", (e) => { $("#limitNote").hidden = e.target.value.length < e.target.maxLength; });
  document.addEventListener("click", (e) => {
    const say = e.target.closest("[data-say]");
    if (say) { send(say.dataset.say); return; }
    if (e.target.closest("[data-change]")) {
      $("#input").placeholder = "What should I change? e.g. make it two, less spicy, remove the dosa";
      $("#input").focus();
      return;
    }
    const q = e.target.closest("[data-qty]");
    if (q) {
      const { qty: dish, step } = q.dataset;
      if (!state.cartClicks.has(dish)) state.cartClicks.set(dish, []);
      state.cartClicks.get(dish).push(Number(step));
      sendCartClicks();
    }
    if (e.target.matches("[data-close]")) e.target.closest("dialog").close();
  });

  $("#btnSpeak").addEventListener("click", (e) => {
    state.speak = !state.speak;
    e.currentTarget.setAttribute("aria-pressed", String(state.speak));
    e.currentTarget.textContent = state.speak ? "🔊" : "🔈";
    if (!state.speak && "speechSynthesis" in window) speechSynthesis.cancel();
  });

  $("#btnLogout").addEventListener("click", logout);
  window.addEventListener("beforeunload", () => { state.leaving = true; });

  $("#btnProfile").addEventListener("click", () => {
    const f = $("#profileForm"), p = state.profile;
    f.name.value = p.name; f.city.value = p.city; f.address_line.value = p.address_line;
    f.diet.value = p.diet; f.budget.value = p.budget;
    f.querySelectorAll('input[name="allergens"]').forEach((i) => { i.checked = p.allergens.includes(i.value); });
    $("#profileError").textContent = "";
    $("#profileDialog").showModal();
  });
  $("#profileForm").addEventListener("submit", async (e) => {
    if (e.submitter?.value !== "save") return;
    e.preventDefault();
    try {
      state.profile = await api("/api/me", { method: "PUT", body: JSON.stringify(formJson(e.target)) });
      renderProfileChip();
      $("#profileDialog").close();
      refreshCart();
    } catch (err) { $("#profileError").textContent = err.message; }
  });

  $("#btnMcp").addEventListener("click", () => $("#mcpDialog").showModal());
  $("#btnNewToken").addEventListener("click", async () => {
    const r = await api("/api/me/mcp-token", { method: "POST" }).catch((err) => { $("#mcpConfig").textContent = err.message; });
    $("#mcpConfig").hidden = false;
    if (!r) return;
    $("#mcpConfig").textContent = `MCP URL: ${r.mcp_url}\nAuthorization: Bearer ${r.token}\n\nCursor (~/.cursor/mcp.json):\n${JSON.stringify(r.client_config, null, 2)}`;
    $("#btnCopyMcp").hidden = false;
  });
  $("#btnCopyMcp").addEventListener("click", () => navigator.clipboard.writeText($("#mcpConfig").textContent));

  $("#btnGroup").addEventListener("click", async () => {
    try {
      const r = await api("/api/group", { method: "POST" });
      $("#groupLink").value = `${location.origin}${r.path}`;
      $("#groupDialog").showModal();
    } catch (err) { addEl("notice warn", esc(err.message)); }
  });
  $("#btnStopGroup").addEventListener("click", async () => {
    try { await api("/api/group", { method: "DELETE" }); } catch (err) { addEl("notice warn", esc(err.message)); }
    $("#groupDialog").close();
  });
  $("#btnCopyGroup").addEventListener("click", () => navigator.clipboard.writeText($("#groupLink").value));

  $("#btnCancelOrder").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try { renderOrder(await api(`/api/orders/${btn.dataset.order}/cancel`, { method: "POST", body: "{}" })); }
    catch (err) { addEl("notice warn", esc(err.message)); }
    finally { btn.disabled = false; }
  });

  // The header wraps to more lines on narrow screens; the chat gets the height that is left.
  new ResizeObserver(() => document.documentElement.style.setProperty("--header", `${$(".topbar").offsetHeight}px`)).observe($(".topbar"));

  // Keep the cart panel fresh when friends add to a group cart.
  setInterval(() => { if (state.token && !state.busy && !document.hidden) refreshCart(); }, 8000);
}

fillSelects();
wire();
setupMic();
state.token ? showApp() : showAuth();
