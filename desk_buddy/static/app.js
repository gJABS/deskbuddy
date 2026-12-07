import {
  deliver, enableAlerts, notificationState, prepareSound, previewSound, soundLocked, SOUND_GROUPS,
} from "./alerts.js";
import { Camera, listCameras, makeTicker } from "./camera.js";

const $ = (id) => document.getElementById(id);
const CAMERA_KEY = "deskbuddy.camera";

const STATUS = {
  good:         { tone: "good",  title: "Good posture",       sub: "You're sitting close to your calibrated position." },
  slouching:    { tone: "warn",  title: "Slouching",          sub: "Your head has dropped toward your shoulders." },
  leaning_in:   { tone: "warn",  title: "Leaning in",         sub: "You're closer to the screen than when you calibrated." },
  tilted:       { tone: "warn",  title: "Leaning to one side", sub: "Your shoulders aren't level." },
  phone:        { tone: "phone", title: "On your phone",      sub: "A phone is in your hands or near your face." },
  away:         { tone: "idle",  title: "Away",               sub: "No one is in view. Timers reset." },
  unclear:      { tone: "idle",  title: "Can't see you clearly", sub: "Keep your head and both shoulders in frame." },
  paused:       { tone: "idle",  title: "Paused",             sub: "Monitoring and reminders are off." },
  starting:     { tone: "idle",  title: "Checking your posture…", sub: "The first reading takes about a second." },
  no_feed:      { tone: "idle",  title: "Camera not connected", sub: "Turn on the camera in this page and keep the tab open." },
  uncalibrated: { tone: "idle",  title: "Calibrate to start", sub: "Sit up straight, look at your screen, then press Calibrate." },
};
const TONE_VAR = { good: "--good", warn: "--warn", phone: "--phone", idle: "--idle" };
const POSTURE_LABELS = { upright: "Upright", slouching: "Slouching", leaning_in: "Leaning in", tilted: "Tilted" };
const HEADER_LABELS = {
  laya: "Laya connected", stored: "Laya (precomputed)", rule: "Laya unavailable · using rule",
};
const UNREACHABLE = "Can't reach Desk Buddy. If you run it yourself, start it with: python -m desk_buddy";
const CONFIG_RETRY_MS = 5000;

let lastAlertId = null;
let latestStatus = null;
let camera = null;
let cameraState = { phase: "loading", message: "" };
let lastCalibrationPhase = null;
let saveTimer = null;
let polling = false;
let study = null; // from /api/status, or null

function fmtTime(s) {
  s = Math.round(s || 0);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60), r = s % 60;
  if (m < 60) return r ? `${m} min ${r} s` : `${m} min`;
  const h = Math.floor(m / 60);
  return `${h} h ${m % 60} min`;
}

// e.g. "2m 53s"
function fmtShort(s) {
  s = Math.round(s || 0);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), 5000);
}

async function api(path, body) {
  const opts = body === undefined ? { method: "POST" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function renderStatus(st) {
  const info = STATUS[st.status] || STATUS.unclear;
  const card = $("status-card");
  card.dataset.tone = info.tone;
  $("status-title").textContent = info.title;
  $("status-sub").textContent = info.sub;

  const badge = $("badge");
  badge.textContent = info.title;
  badge.style.setProperty("--tone", `var(${TONE_VAR[info.tone]})`);

  meter("posture", st.posture_elapsed, st.settings.slouch_delay_s);
  meter("phone", st.phone_elapsed, st.settings.phone_delay_s, !st.settings.detect_phone);

  const pause = $("pause");
  pause.textContent = st.paused ? "Resume" : "Pause";
  pause.classList.toggle("resume", st.paused);
  $("calibrate").textContent = st.calibrated ? "Recalibrate" : "Calibrate";
}

function meter(kind, elapsed, delay, off) {
  const fill = $(`${kind}-bar`);
  const label = $(`${kind}-time`);
  if (off) {
    fill.style.width = "0%";
    label.textContent = "off";
    return;
  }
  const pct = Math.min(100, (elapsed / Math.max(delay, 0.1)) * 100);
  fill.style.width = `${pct}%`;
  fill.classList.toggle("full", pct >= 100);
  label.textContent = elapsed > 0 ? `${fmtTime(elapsed)} of ${fmtTime(delay)}` : `reminder after ${fmtTime(delay)}`;
}

function renderJudgment(st) {
  const j = st.judgment;
  const live = j && !["away", "paused", "uncalibrated", "unclear", "starting", "no_feed"].includes(st.status);
  if (!live) {
    $("posture-text").textContent = st.status === "uncalibrated"
      ? "Laya compares your posture with a calibrated upright position. Calibrate first."
      : "No current reading.";
    $("probs").innerHTML = "";
    $("phone-text").textContent = "";
    $("phone-prob").innerHTML = "";
    $("source").textContent = "";
    return;
  }
  $("posture-text").textContent = j.posture_text;
  const tone = `var(${TONE_VAR[j.posture === "upright" ? "good" : "warn"]})`;
  const pp = j.posture_probs || {};
  const probs = Object.keys(POSTURE_LABELS).filter((k) => k in pp).map((k) => [k, pp[k]]);
  $("probs").innerHTML = probs.length
    ? probs.map(([k, v]) => probRow(POSTURE_LABELS[k] || k, v, k === j.posture, tone)).join("")
    : `<div class="small muted">Decided by the fallback rule: ${POSTURE_LABELS[j.posture] || j.posture}</div>`;

  $("phone-text").textContent = j.phone_text;
  $("phone-prob").innerHTML = j.phone_text && j.phone_prob != null
    ? probRow("Phone in use", j.phone_prob, j.phone, "var(--phone)") : "";

  $("source").textContent = j.source === "laya" ? `laya · ${Math.round(j.latency_ms)} ms`
    : j.source === "stored" ? "Laya (precomputed)" : "fallback rule";
}

function probRow(label, p, top, tone) {
  const pct = Math.round(p * 100);
  return `<div class="prob${top ? " top" : ""}" style="--tone:${tone}">
    <span>${label}</span><div class="bar"><div class="bar-fill" style="width:${pct}%"></div></div>
    <span class="pct">${pct}%</span></div>`;
}

function renderStats(st) {
  const s = st.stats;
  $("stat-good").textContent = s.monitored_s > 5
    ? `${Math.round(100 * (1 - s.bad_posture_s / s.monitored_s))}%` : "–";
  $("stat-monitored").textContent = fmtShort(s.monitored_s);
  $("stat-palerts").textContent = s.posture_alerts;
  $("stat-pickups").textContent = s.phone_pickups;
  $("stat-phone").textContent = fmtShort(s.phone_s);
}

function alertTime(a) {
  return new Date(a.time * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function feedbackButtons(a) {
  if (!study || !study.ask_feedback || a.kind === "test") return "";
  if (a.answer) return `<div class="feedback muted">${a.answer === "right" ? "You said this was right." : "You said this was wrong."}</div>`;
  return `<div class="feedback" data-id="${a.id}"><span class="muted">Was this right?</span>
    <button class="link" data-answer="right">Yes</button><button class="link" data-answer="wrong">No</button></div>`;
}

function renderAlerts(st) {
  const list = $("alerts");
  if (!st.alerts.length) {
    list.innerHTML = `<li class="muted">None yet.</li>`;
  } else {
    list.innerHTML = st.alerts.map((a) =>
      `<li class="${esc(a.kind)}"><span>${esc(a.message)}${feedbackButtons(a)}</span><time>${alertTime(a)}</time></li>`,
    ).join("");
  }
  const newestId = st.alerts.length ? st.alerts[0].id : 0;
  if (lastAlertId !== null) {
    // ids going backwards: the session restarted, so everything listed is new
    const since = newestId < lastAlertId ? 0 : lastAlertId;
    const fresh = st.alerts.filter((a) => a.id > since);
    if (fresh.length) toast(fresh[0].message);
    const shown = deliver(fresh.reverse(), st.settings);
    if (st.study) sendReceipts(fresh, shown);
  }
  lastAlertId = newestId;
}

function sendReceipts(alerts, shown) {
  for (const a of alerts) {
    if (a.kind === "test") continue;
    const receipt = { id: a.id, notification: shown.notification, sound: shown.sound, visible: !document.hidden };
    api("/api/study/delivered", receipt).catch(() => {}); // a lost receipt only leaves a blank in the log
  }
}

async function onFeedback(e) {
  const button = e.target.closest("[data-answer]");
  if (!button) return;
  try {
    await api("/api/study/feedback", { id: Number(button.closest("[data-id]").dataset.id), answer: button.dataset.answer });
    toast("Thanks, that helps the study.");
    poll();
  } catch (err) {
    toast(err.message);
  }
}

function coverShown(st) {
  return !!(st.study && st.study.block && st.study.block.cover_page);
}

function renderStudy(st) {
  study = st.study;
  $("study-card").hidden = !study;
  const covered = coverShown(st);
  $("study-cover").hidden = !covered;
  $("recal-banner").hidden = !(study && study.recalibrate && st.calibrated);
  const locked = !!(study && study.block && study.block.lock_settings);
  for (const el of $("settings-form").elements) {
    if (el.name) el.disabled = locked;
  }
  $("settings-lock").hidden = !locked;
  if (!study) return;
  $("study-id").textContent = study.participant;
  if (covered) {
    const latest = st.alerts.find((a) => a.kind !== "test");
    $("cover-reminder").innerHTML = latest
      ? `<p>${esc(latest.message)} <time class="muted">${alertTime(latest)}</time></p>${feedbackButtons(latest)}` : "";
    $("cover-pause").textContent = st.paused ? "Resume" : "Pause";
  }
}

const utcOffset = () => -new Date().getTimezoneOffset();

// ?join=... asks to join; after that, each page load is a new visit
async function initStudy(config) {
  const params = new URLSearchParams(location.search);
  const invite = params.get("join");
  if (invite) {
    params.delete("join");
    history.replaceState(null, "", location.pathname + (params.size ? `?${params}` : "") + location.hash);
    if (!config.research) toast("This Desk Buddy server isn't running a study.");
    else if (await askToJoin(invite)) return; // joining starts the first visit
  }
  if (config.study) api("/api/study/visit", { utc_offset_min: utcOffset() }).catch((e) => toast(e.message));
}

function askToJoin(invite) {
  $("consent").hidden = false;
  $("consent-join").focus();
  return new Promise((resolve) => {
    $("consent-join").onclick = async () => {
      try {
        const r = await api("/api/study/join", { invite, utc_offset_min: utcOffset() });
        await api("/api/study/visit", { utc_offset_min: utcOffset() });
        $("consent").hidden = true;
        toast(`You've joined the study as ${r.study.participant}. Sit up straight and press Calibrate to start.`);
        resolve(true);
      } catch (e) {
        $("consent-msg").textContent = e.message;
      }
    };
    $("consent-cancel").onclick = () => {
      $("consent").hidden = true;
      resolve(false);
    };
  });
}

async function leaveStudy(remove) {
  const question = remove
    ? "Delete all your study data, from every day you took part? This can't be undone, and you'll leave the study."
    : "Leave the study? Desk Buddy will stop saving study data. What's saved so far is kept.";
  if (!confirm(question)) return;
  try {
    await api("/api/study/leave", { delete: remove });
    toast(remove ? "Your study data is deleted." : "You've left the study.");
    poll();
  } catch (e) {
    toast(e.message);
  }
}

function notificationProblem() {
  return {
    denied: "Notifications are blocked for this site. Allow them in your browser's site settings. Reminders still appear on this page.",
    unsupported: "This browser can't show desktop notifications. Reminders still appear on this page.",
  }[notificationState()] || "";
}

function renderAlertAccess(st) {
  const s = st.settings;
  $("enable-alerts").hidden = !((s.notify_desktop && notificationState() === "default") || (s.notify_sound && soundLocked()));
  $("alert-access").textContent = s.notify_desktop ? notificationProblem() : "";
}

function renderCalibration(st) {
  const c = st.calibration;
  const overlay = $("calib-overlay");
  overlay.hidden = !c.active;
  $("calibrate").disabled = c.active;
  if (c.active) {
    const measuring = c.phase === "measure";
    $("calib-title").textContent = measuring ? "Hold still…" : "Sit up straight";
    $("calib-sub").textContent = measuring
      ? "Measuring your upright position."
      : "Look at your screen, as you would while working.";
    $("ring-fill").style.strokeDashoffset = String(326.7 * (1 - (measuring ? c.progress : 0)));
  }
  const phase = c.phase || (c.error ? "error" : null);
  if (lastCalibrationPhase && lastCalibrationPhase !== phase) {
    if (phase === "done") toast("Calibrated. Desk Buddy will compare your posture with this position.");
    else if (phase === "error") toast(c.error);
  }
  lastCalibrationPhase = phase;
}

function renderHeader(st) {
  const pill = $("laya-pill");
  pill.classList.toggle("ok", st.laya.source !== "rule");
  pill.classList.toggle("bad", st.laya.source === "rule");
  $("laya-label").textContent = HEADER_LABELS[st.laya.source];
  pill.title = `${st.laya.message}\nClick to check again.`;

  const running = cameraState.phase === "running";
  const label = cameraState.source === "file" ? "video file" : "camera";
  $("fps-pill").textContent = running ? `${label} · ${Math.round(camera.fps)} fps` : "camera off";
  const info = STATUS[st.status] || STATUS.unclear;
  // a covered session gives no posture feedback, not even in the tab title
  const title = coverShown(st) ? "Study session" : info.title;
  document.title = running ? `Desk Buddy · ${title}` : "Desk Buddy";
}

function renderCameraState(state) {
  cameraState = state;
  const overlay = $("cam-overlay");
  overlay.hidden = state.phase === "running";
  overlay.classList.toggle("error", state.phase === "error");
  $("cam-title").textContent = {
    loading: "Getting ready…", requesting: "Allow camera access", error: "Camera unavailable",
  }[state.phase] || "";
  if (state.message) $("cam-text").textContent = state.message;
  $("cam-start").hidden = state.phase !== "error";
  $("use-camera").hidden = state.source !== "file";
}

const OUTPUTS = { slouch_delay_s: "o-slouch", phone_delay_s: "o-phone", alert_cooldown_s: "o-cooldown", grace_s: "o-grace" };

function fillSettings(settings) {
  const form = $("settings-form");
  $("sound-select").innerHTML = SOUND_GROUPS.map(([group, names]) =>
    `<optgroup label="${group}">${names.map((n) => `<option>${n}</option>`).join("")}</optgroup>`).join("");
  prepareSound(settings.sound_name);
  for (const [key, value] of Object.entries(settings)) {
    const inputs = form.querySelectorAll(`[name="${key}"]`);
    inputs.forEach((el) => {
      if (el.type === "checkbox") el.checked = !!value;
      else if (el.type === "radio") el.checked = el.value === value;
      else el.value = value;
    });
    if (OUTPUTS[key]) $(OUTPUTS[key]).textContent = fmtTime(value);
  }
}

function readField(el) {
  if (el.type === "checkbox") return el.checked;
  if (el.type === "range" || el.type === "number") return Number(el.value);
  return el.value;
}

function onSettingsInput(e) {
  const el = e.target;
  if (!el.name) return;
  if (OUTPUTS[el.name]) $(OUTPUTS[el.name]).textContent = fmtTime(Number(el.value));
  if (el.type === "radio" && !el.checked) return;
  if (el.name === "notify_desktop" && el.checked) enableAlerts();
  if (el.name === "sound_name") previewSound(el.value);
  clearTimeout(saveTimer);
  const change = { [el.name]: readField(el) };
  saveTimer = setTimeout(async () => {
    try {
      await api("/api/settings", change);
      $("settings-msg").textContent = "Saved.";
    } catch (err) {
      $("settings-msg").textContent = err.message;
    }
    setTimeout(() => ($("settings-msg").textContent = ""), 1500);
  }, el.type === "range" ? 250 : 0);
}

function showUnavailable(message) {
  $("status-title").textContent = "Disconnected";
  $("status-sub").textContent = message;
  $("status-card").dataset.tone = "idle";
}

async function poll() {
  if (polling) return; // a slow response shouldn't pile up requests
  polling = true;
  try {
    const res = await fetch("/api/status", { cache: "no-store" });
    const st = await res.json();
    if (!res.ok) {
      showUnavailable(st.error);
      return;
    }
    latestStatus = st;
    if (camera) camera.detectPhone = st.settings.detect_phone;
    renderStudy(st);
    renderHeader(st);
    renderStatus(st);
    renderJudgment(st);
    renderStats(st);
    renderAlerts(st);
    renderCalibration(st);
    renderAlertAccess(st);
  } catch (_) {
    showUnavailable(UNREACHABLE);
  } finally {
    polling = false;
  }
}

// must finish first: its response sets the session cookie, else every request starts a new session
async function loadConfig() {
  for (;;) {
    try {
      const res = await fetch("/api/config");
      const config = await res.json();
      if (res.ok) return config;
      showUnavailable(config.error);
    } catch (_) {
      showUnavailable(UNREACHABLE);
    }
    await new Promise((resolve) => setTimeout(resolve, CONFIG_RETRY_MS));
  }
}

async function init() {
  $("calibrate").addEventListener("click", () => api("/api/calibrate").catch((e) => toast(e.message)));
  $("pause").addEventListener("click", (e) =>
    api(e.target.textContent === "Resume" ? "/api/resume" : "/api/pause").catch((err) => toast(err.message)));
  $("test-alert").addEventListener("click", () => {
    enableAlerts();
    api("/api/test-alert").catch((e) => toast(e.message));
  });
  $("enable-alerts").addEventListener("click", async () => {
    await enableAlerts();
    const problem = notificationProblem();
    if (problem) toast(problem);
  });
  $("reset-stats").addEventListener("click", () => api("/api/reset-stats"));
  $("laya-pill").addEventListener("click", async () => {
    const r = await api("/api/recheck-laya").catch((e) => ({ message: e.message }));
    toast(r.message);
  });
  $("settings-form").addEventListener("input", onSettingsInput);
  if (location.hash === "#settings") $("settings").open = true;
  for (const el of document.querySelectorAll(".notice")) el.replaceChildren($("notice-text").content.cloneNode(true));
  $("alerts").addEventListener("click", onFeedback);
  $("cover-reminder").addEventListener("click", onFeedback);
  $("cover-pause").addEventListener("click", (e) =>
    api(e.target.textContent === "Resume" ? "/api/resume" : "/api/pause").catch((err) => toast(err.message)));
  $("study-leave").addEventListener("click", () => leaveStudy(false));
  $("study-delete").addEventListener("click", () => leaveStudy(true));

  const config = await loadConfig();
  fillSettings(config.settings);
  initStudy(config); // runs alongside the camera: joining waits for the person's answer
  // a worker keeps pace in background tabs
  makeTicker(500, poll).start();
  poll();
  await startCamera(config.assets);
}

async function startCamera(assets) {
  camera = new Camera({
    video: $("video"), canvas: $("overlay"), getStatus: () => latestStatus, onState: renderCameraState,
  });
  try {
    await camera.init(assets);
  } catch (err) {
    renderCameraState({ phase: "error", message: `Couldn't load MediaPipe: ${err.message}` });
    return;
  }
  const saved = storage("get", CAMERA_KEY);
  const ok = await camera.startCamera(saved) || (saved && await camera.startCamera(null));
  if (ok) await fillCameraList();

  $("cam-start").addEventListener("click", async () => {
    if (await camera.startCamera($("camera-select").value || null)) await fillCameraList();
  });
  $("camera-select").addEventListener("change", async (e) => {
    storage("set", CAMERA_KEY, e.target.value);
    await camera.startCamera(e.target.value || null);
  });
  $("video-file").addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (file) camera.useFile(file);
    e.target.value = "";
  });
  $("use-camera").addEventListener("click", () => camera.startCamera($("camera-select").value || null));
}

async function fillCameraList() {
  const select = $("camera-select");
  const cams = await listCameras().catch(() => []);
  const active = camera.activeDeviceId();
  select.innerHTML = cams.map((c, i) =>
    `<option value="${esc(c.deviceId)}">${esc(c.label || `Camera ${i + 1}`)}</option>`).join("")
    || `<option value="">Default camera</option>`;
  if (active) select.value = active;
}

// localStorage can be unavailable (private windows), so never let it throw
function storage(op, key, value) {
  try {
    return op === "get" ? localStorage.getItem(key) : localStorage.setItem(key, value);
  } catch (_) {
    return null;
  }
}

init();
