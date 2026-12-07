const FPS = 15;
const PHONE_EVERY_MS = 500; // detection is slower than pose
const PHONE_TTL_MS = 1500; // how long a phone sighting counts after it was last seen
const MIN_VISIBILITY = 0.5;

// MediaPipe pose landmark indices.
const NOSE = 0, L_EAR = 7, R_EAR = 8, L_SHOULDER = 11, R_SHOULDER = 12, L_ELBOW = 13, R_ELBOW = 14,
  L_WRIST = 15, R_WRIST = 16;
const BONES = [[L_SHOULDER, R_SHOULDER], [L_SHOULDER, L_ELBOW], [L_ELBOW, L_WRIST], [R_SHOULDER, R_ELBOW],
  [R_ELBOW, R_WRIST], [L_EAR, NOSE], [NOSE, R_EAR]];
const JOINTS = [NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST];

// from style.css (--skeleton-*)
function skeletonColors() {
  const css = getComputedStyle(document.documentElement);
  const token = (name) => css.getPropertyValue(`--skeleton-${name}`).trim();
  const warn = token("warn");
  return { good: token("good"), slouching: warn, leaning_in: warn, tilted: warn, phone: token("phone"), other: token("other") };
}

// background tabs throttle timers, but not workers
export function makeTicker(intervalMs, onTick) {
  const src = "let id; onmessage = (e) => { clearInterval(id); if (e.data > 0) id = setInterval(() => postMessage(0), e.data); };";
  const worker = new Worker(URL.createObjectURL(new Blob([src], { type: "text/javascript" })));
  worker.onmessage = onTick;
  return {
    start: () => worker.postMessage(intervalMs),
    stop: () => worker.postMessage(0),
  };
}

export class Camera {
  // getStatus: latest /api/status, for overlay colors; onState gets {phase, message, source}
  constructor({ video, canvas, getStatus, onState }) {
    this.video = video;
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.getStatus = getStatus;
    this.onState = onState;
    this.stream = null;
    this.source = "camera";
    this.detectPhone = true;
    this.pose = null;
    this.detector = null;
    this.lastTs = 0;
    this.lastPhoneCheck = 0;
    this.phoneBox = null;
    this.phoneSeen = 0;
    this.sending = false;
    this.fps = 0;
    this._frameTimes = [];
    this.colors = skeletonColors();
    this.ticker = makeTicker(1000 / FPS, () => this._tick());
  }

  async init(assets) {
    this.onState({ phase: "loading", message: "Loading the pose model…" });
    const { FilesetResolver, PoseLandmarker, ObjectDetector } = await import(assets.bundle);
    const fileset = await FilesetResolver.forVisionTasks(assets.wasm);
    // CPU fallback only on load failure; int8 EfficientDet runs wrongly on GPU, so float16 builds
    const create = async (Task, options) => {
      try {
        return await Task.createFromOptions(fileset, { ...options, baseOptions: { ...options.baseOptions, delegate: "GPU" } });
      } catch (_) {
        return Task.createFromOptions(fileset, { ...options, baseOptions: { ...options.baseOptions, delegate: "CPU" } });
      }
    };
    this.pose = await create(PoseLandmarker, {
      baseOptions: { modelAssetPath: assets.pose }, runningMode: "VIDEO", numPoses: 1,
    });
    this.detector = await create(ObjectDetector, {
      baseOptions: { modelAssetPath: assets.objects }, runningMode: "VIDEO",
      categoryAllowlist: ["cell phone"], scoreThreshold: 0.35, maxResults: 1,
    });
  }

  async startCamera(deviceId) {
    this._release();
    this.source = "camera";
    this.onState({ phase: "requesting", message: "Waiting for camera permission…" });
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: { deviceId: deviceId ? { exact: deviceId } : undefined, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
    } catch (err) {
      this.onState({ phase: "error", message: cameraErrorMessage(err) });
      return false;
    }
    this.video.srcObject = this.stream;
    this.video.loop = false;
    await this._play();
    return true;
  }

  async useFile(file) {
    this._release();
    this.source = "file";
    this.video.srcObject = null;
    this.video.src = URL.createObjectURL(file);
    this.video.loop = true;
    await this._play();
  }

  activeDeviceId() {
    const track = this.stream && this.stream.getVideoTracks()[0];
    return track ? track.getSettings().deviceId : null;
  }

  async _play() {
    this.video.muted = true;
    try {
      await this.video.play();
    } catch (err) {
      this.onState({ phase: "error", message: `Couldn't start the video: ${err.message}` });
      return;
    }
    this.onState({ phase: "running", message: "", source: this.source });
    this.ticker.start();
  }

  _release() {
    this.ticker.stop();
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    this.stream = null;
    if (this.video.src && this.video.src.startsWith("blob:")) URL.revokeObjectURL(this.video.src);
    this.video.removeAttribute("src");
  }

  _tick() {
    const v = this.video;
    if (!this.pose || v.readyState < 2 || !v.videoWidth) return;
    const w = v.videoWidth, h = v.videoHeight;
    const now = performance.now();
    const ts = Math.max(Math.round(now), this.lastTs + 1); // VIDEO mode needs increasing timestamps
    this.lastTs = ts;

    const result = this.pose.detectForVideo(v, ts);
    const lm = result.landmarks && result.landmarks[0];
    const points = lm ? lm.map((p) => [p.x * w, p.y * h, p.visibility ?? 0]) : null;

    if (this.detectPhone && points && now - this.lastPhoneCheck >= PHONE_EVERY_MS) {
      this.lastPhoneCheck = now;
      const found = this.detector.detectForVideo(v, ts).detections;
      if (found.length) {
        const b = found[0].boundingBox;
        this.phoneBox = [b.originX, b.originY, b.width, b.height];
        this.phoneSeen = now;
      }
    }
    const phone = this.detectPhone && this.phoneBox && now - this.phoneSeen <= PHONE_TTL_MS ? this.phoneBox : null;

    this._send({ points, width: w, phone });
    if (!document.hidden) this._draw(points, phone, w, h);

    this._frameTimes.push(now);
    while (this._frameTimes.length && now - this._frameTimes[0] > 2000) this._frameTimes.shift();
    this.fps = this._frameTimes.length / 2;
  }

  _send(reading) {
    if (this.sending) return; // drop frames rather than queue them if the server is slow
    this.sending = true;
    fetch("/api/reading", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(reading),
    }).catch(() => {}).finally(() => (this.sending = false));
  }

  _draw(points, phone, w, h) {
    const c = this.canvas, ctx = this.ctx;
    if (c.width !== w || c.height !== h) {
      c.width = w;
      c.height = h;
    }
    ctx.clearRect(0, 0, w, h);
    const st = this.getStatus();
    const color = this.colors[st && st.status] || this.colors.other;
    const line = Math.max(2, Math.round(w / 320));
    // the video is mirrored with CSS, so mirror x
    const X = (x) => w - x;

    if (points) {
      const seen = (i) => points[i][2] >= MIN_VISIBILITY;
      ctx.lineCap = "round";
      ctx.strokeStyle = color;
      ctx.lineWidth = line * 1.5;
      for (const [a, b] of BONES) {
        if (!seen(a) || !seen(b)) continue;
        ctx.beginPath();
        ctx.moveTo(X(points[a][0]), points[a][1]);
        ctx.lineTo(X(points[b][0]), points[b][1]);
        ctx.stroke();
      }
      ctx.fillStyle = "#fff";
      for (const i of JOINTS) {
        if (!seen(i)) continue;
        ctx.beginPath();
        ctx.arc(X(points[i][0]), points[i][1], line * 2.2, 0, Math.PI * 2);
        ctx.fill();
      }

      const ref = st && st.reference;
      if (ref && seen(L_SHOULDER) && seen(R_SHOULDER)) {
        // the nose at calibrated head height, given the current shoulders
        const ls = points[L_SHOULDER], rs = points[R_SHOULDER];
        const width = Math.hypot(ls[0] - rs[0], ls[1] - rs[1]);
        const mid = [(ls[0] + rs[0]) / 2, (ls[1] + rs[1]) / 2];
        const target = [X(mid[0]), mid[1] - ref.head_height * width];
        if (seen(NOSE)) {
          ctx.strokeStyle = color;
          ctx.lineWidth = line;
          ctx.beginPath();
          ctx.moveTo(X(mid[0]), mid[1]);
          ctx.lineTo(X(points[NOSE][0]), points[NOSE][1]);
          ctx.stroke();
        }
        ctx.strokeStyle = "#fff";
        ctx.lineWidth = line;
        ctx.beginPath();
        ctx.arc(target[0], target[1], line * 6, 0, Math.PI * 2);
        ctx.moveTo(target[0] - line * 10, target[1]);
        ctx.lineTo(target[0] + line * 10, target[1]);
        ctx.stroke();
      }
    }

    if (phone) {
      const [x, y, bw, bh] = phone;
      ctx.strokeStyle = this.colors.phone;
      ctx.lineWidth = line * 1.5;
      ctx.strokeRect(X(x + bw), y, bw, bh);
      ctx.fillStyle = this.colors.phone;
      ctx.font = `600 ${line * 8}px system-ui, sans-serif`;
      ctx.fillText("phone", X(x + bw), Math.max(line * 8, y - line * 3));
    }
  }
}

export async function listCameras() {
  const devices = await navigator.mediaDevices.enumerateDevices();
  return devices.filter((d) => d.kind === "videoinput");
}

function cameraErrorMessage(err) {
  switch (err && err.name) {
    case "NotAllowedError":
      return "Camera access is blocked for this page. Click the camera icon in the address bar, allow access, then press Turn on camera.";
    case "NotFoundError":
    case "OverconstrainedError":
      return "No camera was found. Connect one, or choose another in Settings.";
    case "NotReadableError":
      return "The camera is in use by another app, or macOS blocked it for your browser (System Settings > Privacy & Security > Camera).";
    default:
      return `Couldn't start the camera: ${err && err.message ? err.message : err}`;
  }
}
