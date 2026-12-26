// Pure capture / video helpers for the Studio Photo Booth.  No DOM or three.js
// imports so the crop geometry, cover fit and MediaRecorder feature gate can
// be checked in Node or a browser page.

export const ASPECT_PRESETS = Object.freeze({
  native: Object.freeze({ label: 'Viewport (native)', ratio: null }),
  square: Object.freeze({ label: 'Square (1:1)', ratio: 1 }),
  portrait: Object.freeze({ label: 'Portrait (3:4)', ratio: 3 / 4 }),
  widescreen: Object.freeze({ label: 'Widescreen (16:9)', ratio: 16 / 9 }),
});

export const VIDEO_MAX_SECONDS = 15;

export function aspectRatioForPreset(preset) {
  if (preset && Object.prototype.hasOwnProperty.call(ASPECT_PRESETS, preset)) {
    const ratio = ASPECT_PRESETS[preset].ratio;
    if (ratio) return ratio;
  }
  return null;
}

// Central crop of a source pixel rectangle to the requested aspect ratio.
// Returns integer source coordinates/dimensions safe for ctx.drawImage().
export function sourceRectForAspect(width, height, aspectRatio) {
  const sw = Math.max(1, Math.round(Number(width) || 0));
  const sh = Math.max(1, Math.round(Number(height) || 0));
  const ratio = Number(aspectRatio);
  if (!Number.isFinite(ratio) || ratio <= 0) {
    return { sx: 0, sy: 0, sw, sh };
  }
  const sourceRatio = sw / sh;
  let cropW;
  let cropH;
  if (sourceRatio > ratio) {
    cropH = sh;
    cropW = Math.max(1, Math.min(sw, Math.round(sh * ratio)));
  } else {
    cropW = sw;
    cropH = Math.max(1, Math.min(sh, Math.round(sw / ratio)));
  }
  return {
    sx: Math.floor((sw - cropW) / 2),
    sy: Math.floor((sh - cropH) / 2),
    sw: cropW,
    sh: cropH,
  };
}

// Offscreen-canvas dimensions for one Photo Booth aspect choice.  The native
// preset keeps the source canvas untouched; the others use the central crop's
// pixel size (same resolution, no resampling).
export function captureDimensions(sourceWidth, sourceHeight, preset) {
  const width = Math.max(1, Math.round(Number(sourceWidth) || 0));
  const height = Math.max(1, Math.round(Number(sourceHeight) || 0));
  const ratio = aspectRatioForPreset(preset);
  if (ratio == null) {
    return { crop: { sx: 0, sy: 0, sw: width, sh: height }, width, height, cropped: false };
  }
  const crop = sourceRectForAspect(width, height, ratio);
  return { crop, width: crop.sw, height: crop.sh, cropped: true };
}

// CSS/object-fit: cover placement of a source image inside a target canvas.
export function coverRect(sourceWidth, sourceHeight, targetWidth, targetHeight) {
  const sw = Math.max(1, Number(sourceWidth) || 0);
  const sh = Math.max(1, Number(sourceHeight) || 0);
  const tw = Math.max(1, Number(targetWidth) || 0);
  const th = Math.max(1, Number(targetHeight) || 0);
  const scale = Math.max(tw / sw, th / sh);
  const width = sw * scale;
  const height = sh * scale;
  return {
    dx: (tw - width) / 2,
    dy: (th - height) / 2,
    dw: width,
    dh: height,
  };
}

// Feature-detect both canvas.captureStream() and MediaRecorder up front so the
// Record button can be disabled with an explanatory tooltip in browsers that
// cannot encode WebM client-side.
export function detectVideoSupport(env = globalThis) {
  const proto = env && env.HTMLCanvasElement && env.HTMLCanvasElement.prototype;
  if (!proto || typeof proto.captureStream !== 'function') {
    return {
      supported: false,
      mimeType: '',
      reason: 'canvas.captureStream() is not available in this browser.',
    };
  }
  const Recorder = env && env.MediaRecorder;
  if (typeof Recorder !== 'function') {
    return {
      supported: false,
      mimeType: '',
      reason: 'MediaRecorder is not available in this browser.',
    };
  }
  const candidates = [
    'video/webm;codecs=vp9',
    'video/webm;codecs=vp8',
    'video/webm',
  ];
  let mimeType = '';
  if (typeof Recorder.isTypeSupported === 'function') {
    for (const candidate of candidates) {
      try {
        if (Recorder.isTypeSupported(candidate)) {
          mimeType = candidate;
          break;
        }
      } catch (err) {
        // A browser may throw for unknown codec strings; try the next one.
      }
    }
  } else {
    // Older implementations without isTypeSupported still accept the base type.
    mimeType = 'video/webm';
  }
  if (!mimeType) {
    return {
      supported: false,
      mimeType: '',
      reason: 'No WebM video encoder is available in this browser.',
    };
  }
  return { supported: true, mimeType, reason: '' };
}

export function formatClock(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return `${minutes}:${String(rest).padStart(2, '0')}`;
}

export function recordingElapsedSeconds(startedAt, now = performance.now()) {
  const elapsed = (Number(now) - Number(startedAt)) / 1000;
  if (!Number.isFinite(elapsed) || elapsed < 0) return 0;
  return Math.min(VIDEO_MAX_SECONDS, elapsed);
}

export function clampVideoDuration(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.min(VIDEO_MAX_SECONDS, value);
}
