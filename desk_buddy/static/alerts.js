const TITLES = { posture: "Desk Buddy: posture", phone: "Desk Buddy: focus" };

// synthesized; each note is [Hz, start s, length s]
const TONES = {
  Chime: [[880, 0, 0.35], [1318.5, 0.14, 0.5]],
  Ping: [[1568, 0, 0.35]],
  Pop: [[520, 0, 0.09]],
  Bell: [[660, 0, 0.9], [1320, 0, 0.6], [1980, 0, 0.35]],
};
// see sounds/CREDITS.md
const RECORDINGS = {
  "Soft chime": "soft-chime.wav", Handbell: "handbell.wav", "Temple bell": "temple-bell.wav",
  "Ding ding": "ding-ding.wav", "Bicycle bell": "bicycle-bell.wav", "Bright bell": "bright-bell.wav",
  "Ding-dong": "ding-dong.wav",
};
// quietest to most attention-grabbing
export const SOUND_GROUPS = [
  ["Gentle", ["Soft chime", "Handbell", "Temple bell"]],
  ["Standard", ["Chime", "Ping", "Pop", "Bell"]],
  ["Attention", ["Ding ding", "Bicycle bell", "Bright bell", "Ding-dong"]],
];
const DEFAULT_SOUND = "Chime";

// audio stays suspended until the user interacts with the page
const audio = window.AudioContext ? new AudioContext() : null;
const unlockAudio = () => audio && audio.resume();
document.addEventListener("click", unlockAudio, true);
document.addEventListener("keydown", unlockAudio, true);

let notificationsFailed = false;

// "granted", "denied", "default" (not asked yet), or "unsupported".
export function notificationState() {
  return "Notification" in window && !notificationsFailed ? Notification.permission : "unsupported";
}

export function soundLocked() {
  return !!audio && audio.state !== "running";
}

// call from a click; the promise stays pending while the prompt is open
export async function enableAlerts() {
  unlockAudio();
  if (notificationState() !== "default") return;
  if ((await Notification.requestPermission()) === "granted") {
    showNotification({ id: "enabled", message: "Notifications are on. Reminders will appear like this." });
  }
}

// returns what actually reached the person, for the study log
export function deliver(alerts, settings) {
  const shown = { notification: false, sound: false };
  if (!alerts.length) return shown;
  if (settings.notify_desktop && notificationState() === "granted") {
    alerts.forEach(showNotification);
    shown.notification = !notificationsFailed;
  }
  if (settings.notify_sound) shown.sound = playSound(settings.sound_name);
  return shown;
}

function showNotification(alert) {
  try {
    // the tag stops two tabs showing the same reminder
    const n = new Notification(TITLES[alert.kind] || "Desk Buddy", { body: alert.message, tag: `desk-buddy-${alert.id}` });
    n.onclick = () => {
      window.focus();
      n.close();
    };
  } catch (_) {
    // some mobile browsers only allow notifications from a service worker
    notificationsFailed = true;
  }
}

// name -> { ready: Promise that never rejects, buffer: AudioBuffer|null }
const recordings = new Map();

export function prepareSound(name) {
  const file = RECORDINGS[name];
  if (!audio || !file || recordings.has(name)) return;
  const entry = { buffer: null };
  entry.ready = fetch(`/static/sounds/${file}`)
    .then((res) => (res.ok ? res.arrayBuffer() : Promise.reject(new Error(`${file}: HTTP ${res.status}`))))
    .then((bytes) => audio.decodeAudioData(bytes))
    .then((buffer) => { entry.buffer = buffer; }, () => recordings.delete(name)); // a failed load is retried next time
  recordings.set(name, entry);
}

// for Settings previews, where the click has unlocked audio
export async function previewSound(name) {
  prepareSound(name);
  await recordings.get(name)?.ready;
  playSound(name);
}

function playSound(name) {
  // while suspended, notes would all play at the next click
  if (!audio || audio.state !== "running") return false;
  if (RECORDINGS[name]) return playRecording(name);
  const now = audio.currentTime;
  for (const [hz, start, length] of TONES[name] || TONES[DEFAULT_SOUND]) {
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.frequency.value = hz;
    gain.gain.setValueAtTime(0.0001, now + start);
    gain.gain.exponentialRampToValueAtTime(0.25, now + start + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + start + length);
    osc.connect(gain).connect(audio.destination);
    osc.start(now + start);
    osc.stop(now + start + length);
  }
  return true;
}

function playRecording(name) {
  const buffer = recordings.get(name)?.buffer;
  if (!buffer) {
    prepareSound(name); // not ready: load it for the next reminder
    return false;
  }
  const source = audio.createBufferSource();
  source.buffer = buffer;
  source.connect(audio.destination);
  source.start();
  return true;
}
