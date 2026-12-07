// views switch on the URL hash, so back and bookmarks work

const $ = (id) => document.getElementById(id);
const POLL_MS = 2000;
const TICK_MS = 1000;
const STATUS_TEXT = {
  good: "good posture", slouching: "slouching", leaning_in: "leaning in", tilted: "leaning to one side",
  phone: "on their phone", away: "away from the desk", unclear: "can't be seen clearly", paused: "paused",
  starting: "starting", no_feed: "camera off", uncalibrated: "not calibrated",
};
const TONE = { good: "good", slouching: "warn", leaning_in: "warn", tilted: "warn", phone: "phone", unclear: "warn" };

const state = {
  loggedIn: false,
  participants: [],
  conditions: [],
  suggestedId: "",
  clockOffset: 0, // server time minus this computer's, for block timers
  route: {},
  lastHash: "",
  planDirty: false,
  setupDirty: false,
  signatures: {}, // what each live area last showed
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), 5000);
}

async function call(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) showLogin();
  if (!res.ok) throw new Error(data.error || `Something went wrong (HTTP ${res.status}).`);
  return data;
}

async function act(promise, done) {
  try {
    await promise;
    if (done) toast(done);
  } catch (e) {
    toast(e.message);
  }
  await refresh();
}

const serverNow = () => Date.now() / 1000 + state.clockOffset;

function fmtClock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
}

function fmtDuration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : m ? `${m} min ${s % 60} s` : `${s} s`;
}

function ago(t) {
  const hours = (serverNow() - t) / 3600;
  if (hours < 1 / 60) return "just now";
  if (hours < 1) return `${Math.floor(hours * 60)} min ago`;
  if (hours < 24) return `${Math.floor(hours)} h ago`;
  return `${Math.floor(hours / 24)} d ago`;
}

const timeOfDay = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const participant = (pid) => state.participants.find((p) => p.id === pid);
const options = (names, chosen) =>
  names.map((c) => `<option value="${esc(c)}"${c === chosen ? " selected" : ""}>${esc(c)}</option>`).join("");

// redraw only on change, so focus and open menus survive polling
function draw(el, html) {
  if (state.signatures[el.id] === html) return;
  state.signatures[el.id] = html;
  el.innerHTML = html;
  tick();
}

function progress(p) {
  const left = [...p.done];
  const steps = p.order.map((condition) => {
    const i = left.indexOf(condition);
    if (i >= 0) left.splice(i, 1);
    return { condition, done: i >= 0 };
  });
  return { steps, done: steps.filter((s) => s.done).length, next: steps.findIndex((s) => !s.done) };
}

function status(p) {
  if (p.withdrawn) return { text: "Withdrawn", tone: "idle" };
  if (!p.joined) return { text: "Invited, hasn't joined", tone: "idle" };
  if (!p.live) return { text: "Desk Buddy not open", tone: "idle" };
  if (!p.live.connected) return { text: "Open, camera off", tone: "warn" };
  if (!p.live.calibrated_at) return { text: "Online, not calibrated", tone: "warn" };
  return { text: `Online, ${STATUS_TEXT[p.live.status] || p.live.status}`, tone: TONE[p.live.status] || "idle" };
}

const chip = (p) => {
  const s = status(p);
  return `<span class="chip" data-tone="${s.tone}">${esc(s.text)}</span>`;
};

function showLogin() {
  state.loggedIn = false;
  clearInterval(state.poll);
  state.poll = null;
  $("nav").hidden = $("logout").hidden = true;
  showView("login");
  $("login-key").focus();
}

async function login(e) {
  e.preventDefault();
  try {
    await call("POST", "/api/research/login", { key: $("login-key").value });
    $("login-key").value = "";
    $("login-msg").textContent = "";
    await start();
  } catch (err) {
    $("login-msg").textContent = err.message;
  }
}

async function start() {
  if (!(await refresh())) {
    showLogin();
    return;
  }
  state.loggedIn = true;
  $("nav").hidden = $("logout").hidden = false;
  if (!state.poll) state.poll = setInterval(refresh, POLL_MS);
  route();
}

// false when logged out or the server is down
async function refresh() {
  let data;
  try {
    data = await call("GET", "/api/research/participants");
  } catch (e) {
    if (state.loggedIn) toast(e.message);
    return false;
  }
  state.clockOffset = data.now - Date.now() / 1000;
  state.participants = data.participants;
  state.conditions = data.conditions;
  state.suggestedId = data.suggested_id;
  if (state.route.view === "participants") renderParticipants();
  if (state.route.view === "participant") renderParticipantLive();
  return true;
}

function tick() {
  for (const el of document.querySelectorAll("[data-started]")) {
    el.textContent = fmtClock(serverNow() - Number(el.dataset.started));
  }
}

function showView(name) {
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== `view-${name}`;
}

function parseRoute() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "setup") return { view: "setup" };
  if (parts[0] === "p" && parts[1]) {
    return { view: "participant", pid: parts[1], tab: ["plan", "results"].includes(parts[2]) ? parts[2] : "session" };
  }
  return { view: "participants" };
}

function route() {
  if (!state.loggedIn) return;
  const next = parseRoute();
  const prev = state.route;
  const leaving = (prev.view === "setup" && next.view !== "setup" && state.setupDirty)
    || (prev.tab === "plan" && (next.pid !== prev.pid || next.tab !== "plan") && state.planDirty);
  if (leaving && !confirm("You have unsaved changes. Leave without saving them?")) {
    history.replaceState(null, "", state.lastHash);
    return;
  }
  if (leaving) state.setupDirty = state.planDirty = false;
  state.route = next;
  state.lastHash = location.hash || "#/";
  for (const link of document.querySelectorAll("[data-nav]")) {
    const current = link.dataset.nav === (next.view === "setup" ? "setup" : "participants");
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  showView(next.view);
  if (next.view === "participants") renderParticipants();
  if (next.view === "participant") openParticipant(prev);
  if (next.view === "setup" && prev.view !== "setup") loadSetup();
  if (next.view !== prev.view || next.pid !== prev.pid) {
    document.querySelector(`#view-${next.view} h1`).focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

function renderParticipants() {
  const order = (p) => (p.live && p.live.connected ? 0 : p.live ? 1 : p.joined ? 2 : 3);
  const active = state.participants.filter((p) => !p.withdrawn).sort((a, b) => order(a) - order(b));
  const withdrawn = state.participants.filter((p) => p.withdrawn);
  draw($("plist"), active.length ? active.map(participantRow).join("")
    : `<li class="empty">No participants yet. Add one to get an invite link.</li>`);
  $("withdrawn").hidden = !withdrawn.length;
  $("withdrawn").querySelector("summary").textContent = `Withdrawn (${withdrawn.length})`;
  draw($("wlist"), withdrawn.map(participantRow).join(""));
}

function participantRow(p) {
  const { done, steps, next } = progress(p);
  const block = p.live && p.live.block;
  const lab = steps.length
    ? `Lab: ${done} of ${steps.length} done${next >= 0 ? `, next ${esc(steps[next].condition)}` : ""}` : "No lab order";
  const today = p.today_condition
    ? `<span>Today: ${esc(p.today_condition)}${p.schedule_stopped ? " (ended for today)" : ""}</span>` : "";
  return `<li><a class="prow" href="#/p/${encodeURIComponent(p.id)}/session">
    <span class="prow-id">${esc(p.id)}</span>
    ${chip(p)}
    ${block ? `<span class="running-pill">${esc(block.condition)} <span data-started="${block.started}"></span></span>` : ""}
    <span class="prow-meta"><span>${lab}</span>${today}</span>
  </a></li>`;
}

function openAdd() {
  $("add-form").hidden = false;
  $("add-open").hidden = true;
  $("add-id").value = state.suggestedId;
  $("add-id").select();
}

function closeAdd() {
  $("add-form").hidden = true;
  $("add-open").hidden = false;
}

async function addParticipant(e) {
  e.preventDefault();
  const id = $("add-id").value.trim() || state.suggestedId;
  try {
    await call("POST", "/api/research/participants", { id });
    closeAdd();
    await refresh();
    location.hash = `#/p/${encodeURIComponent(id)}/session`;
    toast(`${id} added. Send them the invite link.`);
  } catch (err) {
    toast(err.message);
  }
}

function openParticipant(prev) {
  const { pid, tab } = state.route;
  const p = participant(pid);
  if (!p) {
    toast(`There's no participant ${pid}.`);
    location.hash = "#/";
    return;
  }
  $("p-title").textContent = pid;
  for (const link of document.querySelectorAll("[data-tab]")) {
    link.href = `#/p/${encodeURIComponent(pid)}/${link.dataset.tab}`;
    link.setAttribute("aria-selected", String(link.dataset.tab === tab));
  }
  for (const name of ["session", "plan", "results"]) $(`tab-${name}`).hidden = name !== tab;
  const fresh = prev.pid !== pid;
  if (fresh) state.signatures = {};
  renderParticipantLive();
  if (tab === "plan" && (fresh || prev.tab !== "plan")) renderPlan(p);
  if (tab === "results" && (fresh || prev.tab !== "results")) loadResults();
}

function renderParticipantLive() {
  const p = participant(state.route.pid);
  if (!p) return;
  const s = status(p);
  $("p-chip").dataset.tone = s.tone;
  $("p-chip").textContent = s.text;
  if (state.route.tab === "session") renderSession(p);
}

function renderSession(p) {
  const showInvite = !p.joined && !p.withdrawn;
  $("invite-card").hidden = !showInvite;
  for (const el of document.querySelectorAll(".p-id")) el.textContent = p.id;
  if (showInvite) $("invite-card").querySelector(".invite").value = `${location.origin}/?join=${p.invite}`;
  $("note-form").hidden = !p.live || !!p.withdrawn;
  draw($("block-panel"), blockPanel(p));
  draw($("ready"), readyList(p));
  const { steps, next } = progress(p);
  const running = p.live && p.live.block && !p.live.block.scheduled ? p.live.block.condition : null;
  draw($("order-steps"), steps.length ? steps.map((step, i) => {
    const now = running === step.condition && i === next;
    const mark = step.done ? "done" : now ? "running" : i === next ? "next" : "";
    const label = step.done ? "Done" : now ? "Running" : i === next ? "Next" : "";
    return `<li class="${mark}"><span>${esc(step.condition)}</span>${label ? `<span class="step-label">${label}</span>` : ""}</li>`;
  }).join("") : `<li class="empty">No lab order. Set one on the Plan tab.</li>`);
  $("today-note").textContent = p.today_condition
    ? `Field schedule today: ${p.today_condition}${p.schedule_stopped ? ", ended for today" : ""}.` : "";
}

function readyList(p) {
  const live = p.live;
  const calibratedToday = live && live.calibrated_at
    && new Date(live.calibrated_at * 1000).toDateString() === new Date(serverNow() * 1000).toDateString();
  const items = [
    [!!p.joined, "Joined the study", "Open the invite link on their computer and press Join."],
    [!!live, "Desk Buddy is open", "Ask them to open Desk Buddy and keep the tab open."],
    [!!(live && live.connected), "Camera is on", "Ask them to allow the camera in the browser."],
    [!!(live && live.calibrated_at), live && live.calibrated_at ? `Calibrated ${ago(live.calibrated_at)}` : "Calibrated",
      "Ask them to sit up straight and press Calibrate."],
  ];
  const html = items.map(([ok, text, fix]) =>
    `<li class="${ok ? "ok" : "todo"}"><span>${esc(text)}</span>${ok ? "" : `<span class="hint">${esc(fix)}</span>`}</li>`);
  if (live && live.calibrated_at && !calibratedToday) {
    html.push(`<li class="todo"><span>Calibrated on an earlier day</span><span class="hint">Ask them to recalibrate before you start.</span></li>`);
  }
  return html.join("");
}

function blockPanel(p) {
  if (p.withdrawn) {
    return `<p class="block-label">This participant withdrew.</p><p class="hint">Their log was deleted and their invite link no longer works.</p>`;
  }
  const block = p.live && p.live.block;
  if (block) {
    const how = block.scheduled ? "started by the field schedule" : `started at ${timeOfDay(block.started)}`;
    return `<div class="block running">
      <p class="block-label">Running</p>
      <p class="block-cond">${esc(block.condition)}</p>
      <p class="timer" data-started="${block.started}" aria-label="Time in this block"></p>
      <p class="hint">Block ${block.number}, ${how}.</p>
      <button type="button" class="btn primary big" data-act="end">End block</button>
    </div>`;
  }
  const { steps, next } = progress(p);
  const reason = !p.joined ? `Waiting for ${p.id} to join.`
    : !p.live ? `Waiting for ${p.id} to open Desk Buddy.`
    : !p.live.connected ? `Waiting for ${p.id}'s camera to turn on.`
    : !p.live.calibrated_at ? `Waiting for ${p.id} to calibrate.` : "";
  const other = `<details class="folded"><summary>Start a different condition</summary>
    <div class="copy-row"><select id="other-condition" aria-label="Condition">${options(state.conditions)}</select>
    <button type="button" class="btn" data-act="start-other"${reason ? " disabled" : ""}>Start</button></div></details>`;
  if (next < 0) {
    return `<div class="block">
      <p class="block-label">${steps.length ? `All ${steps.length} lab conditions are done.` : "No lab order yet."}</p>
      ${reason ? `<p class="reason">${esc(reason)}</p>` : ""}${other}</div>`;
  }
  const condition = steps[next].condition;
  return `<div class="block ${reason ? "waiting" : "ready"}">
    <p class="block-label">Next in the lab order (${next + 1} of ${steps.length})</p>
    <p class="block-cond">${esc(condition)}</p>
    ${reason ? `<p class="reason">${esc(reason)}</p>` : ""}
    <button type="button" class="btn primary big" data-act="start" data-condition="${esc(condition)}"${reason ? " disabled" : ""}>Start ${esc(condition)}</button>
    ${other}
  </div>`;
}

function onBlockPanel(e) {
  const button = e.target.closest("[data-act]");
  if (!button) return;
  const pid = state.route.pid;
  const base = `/api/research/participants/${encodeURIComponent(pid)}/block`;
  if (button.dataset.act === "end") act(call("DELETE", base), "Block ended.");
  else {
    const condition = button.dataset.act === "start" ? button.dataset.condition : $("other-condition").value;
    act(call("POST", base, { condition }), `Started ${condition}.`);
  }
}

function addNote(note) {
  if (!note.trim()) {
    $("note-text").focus();
    return;
  }
  act(call("POST", `/api/research/participants/${encodeURIComponent(state.route.pid)}/mark`, { note: note.trim() }),
    `Note added: ${note.trim()}`);
  $("note-text").value = "";
}

function renderPlan(p) {
  $("order-edit").innerHTML = "";
  p.order.forEach((c) => addOrderRow(c));
  $("sched-rows").innerHTML = "";
  Object.entries(p.schedule).forEach(([day, c]) => addScheduleRow(day, c));
  // alternate the first condition, so field days are counterbalanced too
  const flip = state.participants.indexOf(p) % 2 === 1;
  $("fill-a").innerHTML = options(state.conditions, state.conditions[flip ? 1 : 0]);
  $("fill-b").innerHTML = options(state.conditions, state.conditions[flip ? 0 : 1]);
  $("fill-start").value = $("fill-start").value || new Date().toISOString().slice(0, 10);
  state.planDirty = false;
}

function addOrderRow(condition) {
  const li = document.createElement("li");
  li.innerHTML = `<select aria-label="Condition">${options(state.conditions, condition)}</select>
    <button type="button" class="icon-btn" data-move="-1" aria-label="Move up">↑</button>
    <button type="button" class="icon-btn" data-move="1" aria-label="Move down">↓</button>
    <button type="button" class="icon-btn" data-drop aria-label="Remove">✕</button>`;
  $("order-edit").append(li);
}

function addScheduleRow(day, condition) {
  const row = document.createElement("div");
  row.className = "sched-row";
  row.innerHTML = `<input type="date" value="${esc(day)}" aria-label="Day" required>
    <select aria-label="Condition">${options(state.conditions, condition)}</select>
    <button type="button" class="icon-btn" data-drop aria-label="Remove this day">✕</button>`;
  $("sched-rows").append(row);
}

function nextDay(iso) {
  const day = iso ? new Date(`${iso}T12:00:00Z`) : new Date();
  if (iso) day.setUTCDate(day.getUTCDate() + 1);
  return day.toISOString().slice(0, 10);
}

function onPlanClick(e) {
  const button = e.target.closest("button");
  if (!button) return;
  if (button.dataset.drop !== undefined) button.closest("li, .sched-row").remove();
  else if (button.dataset.move) {
    const li = button.closest("li");
    const target = button.dataset.move === "-1" ? li.previousElementSibling : li.nextElementSibling;
    if (target) target[button.dataset.move === "-1" ? "before" : "after"](li);
    button.focus();
  } else if (button.id === "order-add") addOrderRow(state.conditions[0]);
  else if (button.id === "sched-add") {
    const days = [...$("sched-rows").querySelectorAll("input")].map((i) => i.value).filter(Boolean).sort();
    addScheduleRow(nextDay(days[days.length - 1]), state.conditions[0]);
  } else if (button.id === "fill") fillSchedule();
  else return;
  state.planDirty = true;
}

function fillSchedule() {
  const start = $("fill-start").value;
  if (!start) {
    toast("Pick the first day.");
    return;
  }
  const pair = [$("fill-a").value, $("fill-b").value];
  const day = new Date(`${start}T12:00:00Z`);
  $("sched-rows").innerHTML = "";
  for (let added = 0; added < Number($("fill-days").value);) {
    const weekend = day.getUTCDay() === 0 || day.getUTCDay() === 6;
    if (!$("fill-weekdays").checked || !weekend) addScheduleRow(day.toISOString().slice(0, 10), pair[added++ % 2]);
    day.setUTCDate(day.getUTCDate() + 1);
  }
  toast("Schedule filled. Check it, then press Save plan.");
}

async function savePlan(e) {
  e.preventDefault();
  const order = [...$("order-edit").querySelectorAll("select")].map((s) => s.value);
  const schedule = {};
  for (const row of $("sched-rows").querySelectorAll(".sched-row")) {
    const [day, condition] = [row.querySelector("input").value, row.querySelector("select").value];
    if (!day) {
      toast("Every schedule row needs a day. Fill it in or remove the row.");
      return;
    }
    if (schedule[day]) {
      toast(`${day} is in the schedule twice. Keep one.`);
      return;
    }
    schedule[day] = condition;
  }
  try {
    await call("PUT", `/api/research/participants/${encodeURIComponent(state.route.pid)}`, { order, schedule });
    state.planDirty = false;
    toast("Plan saved.");
    await refresh();
  } catch (err) {
    toast(err.message);
  }
}

async function loadResults() {
  const pid = state.route.pid;
  $("p-download").href = `/api/research/participants/${encodeURIComponent(pid)}/export`;
  $("effect").innerHTML = `<p class="hint">Loading…</p>`;
  try {
    state.summary = await call("GET", `/api/research/participants/${encodeURIComponent(pid)}/summary`);
  } catch (e) {
    $("effect").innerHTML = `<p class="error-text">${esc(e.message)}</p>`;
    return;
  }
  renderEffect();
  renderSummary();
}

const n = (v, unit = "") => (v === null || v === undefined || v === "" ? "–" : `${v}${unit}`);
const episodes = (count) => `${count} episode${count === 1 ? "" : "s"}`;

function finding(r) {
  const what = r.kind === "posture" ? "poor posture was corrected" : "the phone was put away";
  const on = r.median_response_s === null
    ? `no reminded episode has been corrected yet (${r.n_reminded} reminded, ${r.n_censored} ended another way)`
    : `${what} a median of <b>${r.median_response_s} s</b> after the reminder (${episodes(r.n_reminded)}; ${n(r.corrected_within_window_pct, "%")} within ${r.window_s} s)`;
  const off = !r.off_n
    ? "No reminders-off episode has lasted that long yet, so there's nothing to compare with."
    : `With reminders off, from the same point: <b>${n(r.off_median_response_s, " s")}</b> (${episodes(r.off_n)}; ${n(r.off_corrected_within_window_pct, "%")} within ${r.window_s} s).`;
  return `<p class="finding">With <b>${esc(r.condition)}</b> reminders (after ${r.delay_s} s), ${on}. ${off}</p>`;
}

function renderEffect() {
  const effect = state.summary.effect;
  $("effect").innerHTML = effect.length ? effect.map(finding).join("")
    : `<p class="hint">Nothing to compare yet. This fills in once ${esc(state.route.pid)} has had a reminder in a block with reminders on.</p>`;
}

const SUMMARY_COLUMNS = [
  ["Condition", (r) => esc(r.condition ?? "–")],
  ["Judged time", (r) => fmtDuration(r.judged_s)],
  ["Good posture", (r) => n(r.good_pct, "%")],
  ["Slouching (min per hour)", (r) => n(r.slouch_min_per_hour)],
  ["Sustained episodes per hour", (r) => n(r.sustained_per_hour)],
  ["Reminders sent / held back", (r) => `${r.posture_reminders + r.phone_reminders} / ${r.suppressed_reminders}`],
  ["Answers right / wrong", (r) => `${r.answered_right} / ${r.answered_wrong}`],
  ["Median time to sit up", (r) => n(r.median_response_s, " s")],
  ["Laya agrees with the rule", (r) => n(r.laya_rule_agree_pct, "%")],
];

function renderSummary() {
  if (!state.summary) return;
  const scope = $("summary-scope").value;
  const rows = state.summary.summary.filter((r) => r.scope === scope);
  if (!rows.length) {
    $("summary").innerHTML = `<p class="hint">No data by ${scope} yet.</p>`;
    return;
  }
  const name = (r) => (scope === "block" ? `Block ${r.key}` : scope === "visit" ? `Visit ${String(r.key).split("#")[1]}` : r.key)
    + (r.repeat ? " (repeat)" : "") + (r.scheduled_day ? " (field day)" : "");
  $("summary").innerHTML = `<table class="stack-table"><thead><tr><th>${esc(scope[0].toUpperCase() + scope.slice(1))}</th>${
    SUMMARY_COLUMNS.map(([label]) => `<th>${label}</th>`).join("")}</tr></thead><tbody>${rows.map((r) =>
    `<tr><th scope="row">${esc(name(r))}</th>${SUMMARY_COLUMNS.map(([label, value]) =>
      `<td data-label="${label}">${value(r)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function deleteParticipant() {
  const pid = state.route.pid;
  if (!confirm(`Delete ${pid}? Their log is removed for good and their invite link stops working.`)) return;
  call("DELETE", `/api/research/participants/${encodeURIComponent(pid)}`).then(async () => {
    toast(`${pid} deleted.`);
    await refresh();
    location.hash = "#/";
  }, (e) => toast(e.message));
}

async function loadSetup() {
  try {
    const data = await call("GET", "/api/research/protocol");
    renderSetup(data.protocol, data.saved);
  } catch (e) {
    toast(e.message);
  }
}

function renderSetup(protocol, saved) {
  $("template-note").hidden = saved;
  $("conditions").innerHTML = "";
  for (const [name, cond] of Object.entries(protocol.conditions)) addConditionCard(name, cond);
  $("reference_episode_s").value = protocol.analysis.reference_episode_s;
  $("response_window_s").value = protocol.analysis.response_window_s;
  $("recalibrate_daily").checked = protocol.recalibrate_daily;
  $("ask_feedback_outside_blocks").checked = protocol.ask_feedback_outside_blocks;
  setSetupDirty(false);
}

function addConditionCard(name, cond) {
  const card = $("condition-card").content.firstElementChild.cloneNode(true);
  const settings = cond.settings || {};
  card.querySelector("[data-name]").value = name;
  for (const el of card.querySelectorAll("[data-switch]")) el.checked = cond[el.dataset.switch] ?? true;
  for (const el of card.querySelectorAll("[data-setting]")) {
    const value = settings[el.dataset.setting];
    el.value = value === undefined ? "" : String(value);
  }
  // keep settings this form doesn't show
  const shown = new Set([...card.querySelectorAll("[data-setting]")].map((el) => el.dataset.setting));
  card.dataset.extra = JSON.stringify(Object.fromEntries(Object.entries(settings).filter(([key]) => !shown.has(key))));
  $("conditions").append(card);
  return card;
}

function readSetup() {
  const protocol = { conditions: {}, analysis: {} };
  for (const card of $("conditions").querySelectorAll(".condition")) {
    const cond = { settings: JSON.parse(card.dataset.extra) };
    for (const el of card.querySelectorAll("[data-switch]")) cond[el.dataset.switch] = el.checked;
    for (const el of card.querySelectorAll("[data-setting]")) {
      if (el.value === "") continue;
      cond.settings[el.dataset.setting] = el.type === "number" ? Number(el.value)
        : el.dataset.bool !== undefined ? el.value === "true" : el.value;
    }
    protocol.conditions[card.querySelector("[data-name]").value.trim()] = cond;
  }
  protocol.analysis.reference_episode_s = Number($("reference_episode_s").value);
  protocol.analysis.response_window_s = Number($("response_window_s").value);
  protocol.recalibrate_daily = $("recalibrate_daily").checked;
  protocol.ask_feedback_outside_blocks = $("ask_feedback_outside_blocks").checked;
  return protocol;
}

function setSetupDirty(dirty) {
  state.setupDirty = dirty;
  $("setup-savebar").hidden = !dirty;
}

async function saveSetup(e) {
  e.preventDefault();
  const names = [...$("conditions").querySelectorAll("[data-name]")].map((el) => el.value.trim());
  const twice = names.find((name, i) => names.indexOf(name) !== i);
  if (twice) {
    toast(`Two conditions are called "${twice}". Give each its own name.`);
    return;
  }
  try {
    const data = await call("PUT", "/api/research/protocol", readSetup());
    renderSetup(data.protocol, data.saved);
    toast("Study setup saved. It applies to blocks started from now on.");
    refresh();
  } catch (err) {
    toast(err.message);
  }
}

$("login-form").addEventListener("submit", login);
$("logout").addEventListener("click", async () => {
  await call("POST", "/api/research/logout").catch(() => {});
  showLogin();
});
$("add-open").addEventListener("click", openAdd);
$("add-cancel").addEventListener("click", closeAdd);
$("add-form").addEventListener("submit", addParticipant);
$("block-panel").addEventListener("click", onBlockPanel);
$("note-form").addEventListener("submit", (e) => {
  e.preventDefault();
  addNote($("note-text").value);
});
for (const button of document.querySelectorAll(".chip-btn")) button.addEventListener("click", () => addNote(button.textContent));
for (const button of document.querySelectorAll(".copy-invite")) {
  button.addEventListener("click", () => {
    const input = button.parentElement.querySelector(".invite");
    navigator.clipboard.writeText(input.value).then(() => toast("Invite link copied."), () => input.select());
  });
}
$("plan-form").addEventListener("click", onPlanClick);
$("plan-form").addEventListener("change", () => (state.planDirty = true));
$("plan-form").addEventListener("submit", savePlan);
$("refresh-results").addEventListener("click", loadResults);
$("summary-scope").addEventListener("change", renderSummary);
$("p-delete").addEventListener("click", deleteParticipant);
$("setup-form").addEventListener("input", () => setSetupDirty(true));
$("setup-form").addEventListener("submit", saveSetup);
$("setup-discard").addEventListener("click", loadSetup);
$("add-condition").addEventListener("click", () => {
  const card = addConditionCard("", {});
  card.querySelector("[data-name]").focus();
  setSetupDirty(true);
});
$("conditions").addEventListener("click", (e) => {
  if (!e.target.closest("[data-remove]")) return;
  e.target.closest(".condition").remove();
  setSetupDirty(true);
});
window.addEventListener("hashchange", route);
window.addEventListener("beforeunload", (e) => {
  if (state.setupDirty || state.planDirty) e.preventDefault();
});
setInterval(tick, TICK_MS);

// ?key=... logs in; strip it from the address bar and history first
async function boot() {
  const key = new URLSearchParams(location.search).get("key");
  if (key !== null) {
    history.replaceState(null, "", location.pathname + location.hash);
    try {
      await call("POST", "/api/research/login", { key });
    } catch (err) {
      showLogin();
      $("login-msg").textContent = err.message;
      return;
    }
  }
  await start();
}

boot();
