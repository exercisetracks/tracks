// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useEffect } from "react";

// Dynamic resolution: while the map moves and frames come slowly, draw the
// canvas at fewer pixels and let the browser stretch it; the moment it comes
// to rest, draw it sharp again. The map's content never changes (the same
// tiles, the same labels): only how many pixels each frame fills.
//
// Why: a low-power laptop on a 4K screen. A full-window map there is 8.3
// million pixels a frame, and an integrated GPU that pans 1080p smoothly
// fills 4K at 20-30 frames a second. While the map moves nobody reads street
// names, and a frame at three quarters of the resolution is 56% of the pixels.
// At rest the reverse holds: sharpness is the whole point and nothing redraws.
//
// The catch is that slow frames are not always pixels. On the same laptop
// most of the cost of a zoom is the main thread taking parsed tiles from the
// workers (docs/map-performance-plan.md, phase 7), and fewer pixels buys
// nothing there but a blur. So every step down is a trial: if the next frames
// are not clearly faster, the step is undone and the map is left sharp for a
// while. A screen held to 30 Hz (4K over an old HDMI link) is the same case:
// its frames are 33 ms whatever is drawn, and the trial finds that out.
//
// How it changes the ratio: MapLibre's public setPixelRatio calls resize(),
// which fires movestart/move/moveend when the camera is still, and those wake
// every moveend listener on the page (the idle prefetch, the zoom-ahead, the
// URL hash). The ratio is the map's own _overridePixelRatio, and
// _resizeInternal() is what resize() calls to apply it without the events
// (MapLibre 6.20); setPixelRatio is the fallback if either goes away.
// src/test/DynamicResolution.test.js checks both against the real package.
//
// Resizing a canvas wipes it. If the browser shows a frame between the resize
// and the next draw, that frame is the empty canvas: a black flash, at every
// change of resolution, which is to say during every fast pan. So the resize
// is always followed by a draw in the same task (map.redraw(), synchronous),
// and never made from inside MapLibre's own render event, where a draw would
// start while the last one is still finishing: a change decided there waits
// for the start of the next animation frame.

// The resolutions tried while moving, as fractions of the screen's own pixel
// ratio. Below a half, roads blur into each other even in motion.
export const SCALES = [1, 0.75, 0.5];
// Never below this pixel ratio, whatever the screen: a 4K screen at 100%
// scaling has a ratio of 1, and 0.5 of it is a 1080p frame stretched.
export const MIN_RATIO = 0.5;
// A frame slower than this on average is a slow frame: under 45 a second.
// Frames come at the screen's refresh while all is well (16.7 ms at 60 Hz).
export const SLOW_MS = 22;
// Frames averaged before deciding anything: long enough that one stall (a
// tile arriving) is not a trend, short enough to act within a fraction of a
// second of a slow pan starting.
export const WINDOW = 10;
// A gap this long between two frames is the person holding still mid-drag,
// not a slow frame: MapLibre draws nothing while nothing changes. Kept above
// the frame times of a really struggling map (a tilted 4K view on a weak GPU
// can draw at 5-8 a second), which are the ones most worth judging; a
// shorter pause read as a slow frame only starts a trial, which undoes it.
export const GAP_MS = 250;
// A step down has to make frames at least this much faster to be kept. Pixels
// that are the bottleneck give back far more: three quarters of the
// resolution is 56% of the fill.
export const MIN_GAIN = 0.15;
// After a step down that bought nothing, how long to leave the map sharp.
export const BLOCK_MS = 60_000;
// How long the map has to have stopped before it is drawn sharp again. A
// flick of the wheel ends one move and starts the next within a few frames,
// and resizing the canvas between them would cost more than it gives.
export const REST_MS = 200;

/**
 * The decision, apart from the map so it can be tested frame by frame.
 * `frame(dt)` takes the time since the previous frame and returns the scale
 * to draw at (an entry of SCALES), or null to keep the current one.
 */
export class ResolutionGovernor {
  constructor({ now = () => performance.now() } = {}) {
    this.now = now;
    this.level = 0;
    this.samples = [];
    this.trial = null; // { before: ms, from: level } while a step down is on trial
    this.blockedUntil = 0;
  }

  get scale() {
    return SCALES[this.level];
  }

  /** The map started moving: nothing measured before it counts. */
  start() {
    this.samples = [];
    this.trial = null;
    // The first frame after a canvas resize carries the resize itself.
    this.skip = 1;
  }

  /** The map came to rest: back to full resolution. */
  rest() {
    this.samples = [];
    this.trial = null;
    if (this.level === 0) return null;
    this.level = 0;
    return SCALES[0];
  }

  frame(dt) {
    if (!(dt > 0) || dt > GAP_MS) return null;
    if (this.skip > 0) { this.skip--; return null; }
    this.samples.push(dt);
    if (this.samples.length < WINDOW) return null;
    const mean = this.samples.reduce((s, v) => s + v, 0) / this.samples.length;
    this.samples = [];

    if (this.trial) {
      const helped = mean <= this.trial.before * (1 - MIN_GAIN);
      const from = this.trial.from;
      this.trial = null;
      if (!helped) {
        // Not pixels, or not only: put the sharpness back and stop guessing.
        this.blockedUntil = this.now() + BLOCK_MS;
        this.level = from;
        this.skip = 1;
        return SCALES[this.level];
      }
    }
    if (mean > SLOW_MS && this.level < SCALES.length - 1 && this.now() >= this.blockedUntil) {
      this.trial = { before: mean, from: this.level };
      this.level++;
      this.skip = 1;
      return SCALES[this.level];
    }
    return null;
  }
}

/** The pixel ratio for a scale of the screen's own, never below MIN_RATIO. */
export function ratioFor(scale, devicePixelRatio) {
  const dpr = devicePixelRatio > 0 ? devicePixelRatio : 1;
  if (scale >= 1) return null; // the screen's own: no override
  return Math.max(MIN_RATIO, Math.min(dpr, dpr * scale));
}

/**
 * Draw the canvas at `ratio` (null: the screen's own) without the camera
 * events a public resize fires, and draw it again before returning, so the
 * wiped canvas is never what the screen shows. Not to be called from inside
 * a render event. Returns whether anything changed.
 */
export function applyPixelRatio(map, ratio) {
  if ((map._overridePixelRatio ?? null) === ratio) return false;
  if (typeof map._resizeInternal === "function" && "_overridePixelRatio" in map) {
    map._overridePixelRatio = ratio;
    map._resizeInternal();
    if (typeof map.redraw === "function") map.redraw();
    else map.triggerRepaint?.();
  } else {
    map.setPixelRatio?.(ratio ?? globalThis.devicePixelRatio ?? 1);
  }
  return true;
}

/**
 * Wire the governor to a map. Returns a function that detaches it and puts
 * the full resolution back.
 */
export function attachDynamicResolution(map, {
  governor = new ResolutionGovernor(),
  now = () => performance.now(),
  dpr = () => globalThis.devicePixelRatio || 1,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (t) => clearTimeout(t),
  nextFrame = (fn) => requestAnimationFrame(fn),
  cancelFrame = (h) => cancelAnimationFrame(h),
} = {}) {
  // A ratio someone set on purpose (a print view, a test) is theirs to keep.
  if (map._overridePixelRatio != null) return () => {};
  let moving = false;
  let last = 0;
  let restTimer = null;
  let frame = null;
  let pending = null; // the scale a render event decided on, for the next frame

  const cancelPending = () => {
    if (frame != null) cancelFrame(frame);
    frame = null;
    pending = null;
  };
  const set = (scale) => {
    cancelPending();
    applyPixelRatio(map, ratioFor(scale, dpr()));
  };
  // From a render event: the latest decision wins if two land in one frame.
  const setNextFrame = (scale) => {
    pending = scale;
    if (frame != null) return;
    frame = nextFrame(() => {
      frame = null;
      const s = pending;
      pending = null;
      if (s != null) applyPixelRatio(map, ratioFor(s, dpr()));
    });
  };

  const onMoveStart = () => {
    clearTimer(restTimer);
    restTimer = null;
    if (moving) return;
    moving = true;
    last = 0;
    governor.start();
  };
  const onRender = () => {
    if (!moving) return;
    const t = now();
    const dt = last ? t - last : 0;
    last = t;
    const scale = governor.frame(dt);
    if (scale != null) setNextFrame(scale);
  };
  const onMoveEnd = () => {
    clearTimer(restTimer);
    restTimer = setTimer(() => {
      restTimer = null;
      moving = false;
      const scale = governor.rest();
      if (scale != null) set(scale);
    }, REST_MS);
  };

  map.on("movestart", onMoveStart);
  map.on("render", onRender);
  map.on("moveend", onMoveEnd);
  return () => {
    map.off("movestart", onMoveStart);
    map.off("render", onRender);
    map.off("moveend", onMoveEnd);
    clearTimer(restTimer);
    cancelPending();
    applyPixelRatio(map, null);
  };
}

/** Draw fewer pixels while a slow map moves, all of them at rest. */
export function useDynamicResolution(map, ready, enabled = true) {
  useEffect(() => {
    if (!ready || !map || !enabled) return undefined;
    return attachDynamicResolution(map);
  }, [map, ready, enabled]);
}
