// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Dynamic resolution (pages/maps/hooks/useDynamicResolution.js): fewer pixels
// while a slow map moves, all of them at rest, and never a blur that buys
// nothing. The governor is driven frame by frame; the wiring on a fake map;
// the two MapLibre internals it uses against the real package.
import { describe, expect, it, vi } from "vitest";
import { Map as MapLibreMap } from "maplibre-gl";
import {
  ResolutionGovernor, attachDynamicResolution, applyPixelRatio, ratioFor,
  SCALES, WINDOW, SLOW_MS, BLOCK_MS, REST_MS,
} from "../pages/maps/hooks/useDynamicResolution";

// Feed `n` frames of `ms` each; the last scale the governor asked for, if any.
function feed(g, ms, n) {
  let out = null;
  for (let i = 0; i < n; i++) {
    const s = g.frame(ms);
    if (s != null) out = s;
  }
  return out;
}

describe("the resolution governor", () => {
  it("keeps full resolution while frames keep up", () => {
    // A map that draws at the screen's rate has nothing to gain from a blur.
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    expect(feed(g, 16.7, WINDOW * 5)).toBeNull();
    expect(g.scale).toBe(1);
  });

  it("steps down when frames are slow and keeps the step when it helps", () => {
    // The 4K laptop: fill-bound frames get faster with fewer pixels.
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    expect(feed(g, 35, WINDOW + 1)).toBe(SCALES[1]);
    // The trial: frames at the lower resolution are much faster.
    expect(feed(g, 18, WINDOW + 1)).toBeNull();
    expect(g.scale).toBe(SCALES[1]);
  });

  it("goes down another step if the first was not enough", () => {
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    feed(g, 50, WINDOW + 1);
    expect(feed(g, 30, WINDOW + 1)).toBe(SCALES[2]);
  });

  it("undoes a step that bought nothing and leaves the map sharp for a while", () => {
    // Slow for another reason (the main thread, a 30 Hz screen): fewer pixels
    // would only be a blur. Without the trial this would blur every gesture.
    let t = 0;
    const g = new ResolutionGovernor({ now: () => t });
    g.start();
    expect(feed(g, 33, WINDOW + 1)).toBe(SCALES[1]);
    expect(feed(g, 33, WINDOW + 1)).toBe(SCALES[0]);
    expect(feed(g, 33, WINDOW * 4)).toBeNull();
    t += BLOCK_MS;
    expect(feed(g, 33, WINDOW + 1)).toBe(SCALES[1]);
  });

  it("judges a map struggling at five frames a second", () => {
    // A tilted 4K view on a weak GPU: the case most worth a lower resolution,
    // and slow enough to be mistaken for a pause if the cut-off were low.
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    expect(feed(g, 200, WINDOW + 1)).toBe(SCALES[1]);
  });

  it("does not take a pause in a drag for a slow frame", () => {
    // Holding the mouse still mid-drag draws nothing; the gap is not a frame.
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    for (let i = 0; i < WINDOW * 3; i++) {
      expect(g.frame(i % 2 ? 500 : 16.7)).toBeNull();
    }
  });

  it("does not count the frame that resized the canvas", () => {
    // That frame carries the canvas reallocation, and would make the trial
    // look slower than the resolution it is judging.
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    feed(g, 35, WINDOW + 1);
    g.frame(100); // the resize frame: skipped
    expect(feed(g, 18, WINDOW)).toBeNull();
    expect(g.scale).toBe(SCALES[1]);
  });

  it("returns to full resolution at rest", () => {
    const g = new ResolutionGovernor({ now: () => 0 });
    g.start();
    feed(g, 35, WINDOW + 1);
    expect(g.rest()).toBe(1);
    expect(g.rest()).toBeNull();
  });

  it("calls a frame slow only below 45 a second", () => {
    expect(SLOW_MS).toBeGreaterThan(1000 / 60);
    expect(SLOW_MS).toBeLessThan(1000 / 30);
  });
});

describe("the pixel ratio for a scale", () => {
  it("leaves the screen's own ratio alone at full scale", () => {
    expect(ratioFor(1, 2)).toBeNull();
  });

  it("scales the screen's ratio and never goes below a half", () => {
    expect(ratioFor(0.75, 2)).toBe(1.5);
    expect(ratioFor(0.5, 1)).toBe(0.5);
    expect(ratioFor(0.5, 0.8)).toBe(0.5);
  });
});

// A map with an event bus and the two internals, recording what it was asked.
function fakeMap() {
  const handlers = {};
  return {
    handlers,
    _overridePixelRatio: null,
    resized: 0,
    _resizeInternal() { this.resized++; this.log.push("resize"); },
    redraw() { this.log.push("redraw"); },
    log: [],
    triggerRepaint: vi.fn(),
    setPixelRatio: vi.fn(),
    on(t, f) { (handlers[t] ||= []).push(f); },
    off(t, f) { handlers[t] = (handlers[t] || []).filter((h) => h !== f); },
    fire(t, e) { for (const f of handlers[t] || []) f(e); },
  };
}

describe("dynamic resolution on a map", () => {
  function setup() {
    const map = fakeMap();
    let t = 0;
    const timers = [];
    const rafs = [];
    const detach = attachDynamicResolution(map, {
      governor: new ResolutionGovernor({ now: () => t }),
      now: () => t,
      dpr: () => 1,
      setTimer: (fn, ms) => { const h = { fn, ms }; timers.push(h); return h; },
      clearTimer: (h) => { const i = timers.indexOf(h); if (i >= 0) timers.splice(i, 1); },
      nextFrame: (fn) => { const h = { fn }; rafs.push(h); return h; },
      cancelFrame: (h) => { const i = rafs.indexOf(h); if (i >= 0) rafs.splice(i, 1); },
    });
    // A frame of the browser's: what was queued for it runs, then MapLibre draws.
    const frames = (ms, n) => {
      for (let i = 0; i < n; i++) {
        t += ms;
        for (const h of rafs.splice(0)) h.fn();
        map.fire("render");
      }
    };
    return { map, frames, timers, rafs, detach };
  }

  it("draws fewer pixels during a slow pan and all of them once it rests", () => {
    const { map, frames, timers } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 3);
    expect(map._overridePixelRatio).toBe(0.75);
    map.fire("moveend");
    expect(timers).toHaveLength(1);
    expect(timers[0].ms).toBe(REST_MS);
    timers[0].fn();
    expect(map._overridePixelRatio).toBeNull();
    // Never the public setPixelRatio: its resize fires camera events.
    expect(map.setPixelRatio).not.toHaveBeenCalled();
  });

  it("never resizes the canvas from inside a render event", () => {
    // A redraw started there would begin before MapLibre's own frame ended.
    const { map, frames, rafs } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 2);
    expect(map.resized).toBe(0);
    expect(rafs).toHaveLength(1);
    frames(35, 1);
    expect(map._overridePixelRatio).toBe(0.75);
  });

  it("draws the resized canvas before the browser can show it wiped", () => {
    // A resize clears the canvas; the frame shown between it and the next
    // draw was a black flash on every change of resolution during a pan.
    const { map, frames, timers } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 3);
    expect(map.log).toEqual(["resize", "redraw"]);
    map.fire("moveend");
    timers[0].fn();
    expect(map.log).toEqual(["resize", "redraw", "resize", "redraw"]);
  });

  it("drops a pending change when detached", () => {
    const { map, frames, rafs, detach } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 2);
    detach();
    expect(rafs).toHaveLength(0);
    expect(map._overridePixelRatio).toBeNull();
  });

  it("keeps the low resolution through a quick second move", () => {
    // A flick of the wheel ends one move and starts the next; resizing the
    // canvas twice in between would cost more than it saves.
    const { map, frames, timers } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 3);
    map.fire("moveend");
    map.fire("movestart");
    expect(timers).toHaveLength(0);
    expect(map._overridePixelRatio).toBe(0.75);
  });

  it("ignores frames drawn while the map is still", () => {
    // A tile arriving at rest is a frame too, and says nothing about panning.
    const { map, frames } = setup();
    frames(35, WINDOW * 3);
    expect(map._overridePixelRatio).toBeNull();
  });

  it("puts full resolution back when detached", () => {
    const { map, frames, detach } = setup();
    map.fire("movestart");
    frames(35, WINDOW + 3);
    detach();
    expect(map._overridePixelRatio).toBeNull();
    expect(map.handlers.render).toEqual([]);
  });

  it("leaves a pixel ratio someone set on purpose", () => {
    const map = fakeMap();
    map._overridePixelRatio = 3;
    attachDynamicResolution(map);
    expect(map.handlers.render).toBeUndefined();
  });

  it("falls back to setPixelRatio when the internal resize is gone", () => {
    const map = fakeMap();
    delete map._resizeInternal;
    expect(applyPixelRatio(map, 0.5)).toBe(true);
    expect(map.setPixelRatio).toHaveBeenCalledWith(0.5);
  });

  it("does nothing when the ratio is already the one asked for", () => {
    const map = fakeMap();
    expect(applyPixelRatio(map, null)).toBe(false);
    expect(map.resized).toBe(0);
  });
});

// The internals, on the real package: _overridePixelRatio is what
// getPixelRatio reads, and _resizeInternal is the resize without the events.
describe("dynamic resolution against the real maplibre-gl", () => {
  it("reads the override the governor writes", () => {
    const fake = { _overridePixelRatio: 0.5 };
    expect(MapLibreMap.prototype.getPixelRatio.call(fake)).toBe(0.5);
    fake._overridePixelRatio = null;
    expect(MapLibreMap.prototype.getPixelRatio.call(fake)).toBe(globalThis.devicePixelRatio);
  });

  it("has a redraw that draws at once, replacing a queued frame", () => {
    const abort = vi.fn();
    const fake = { style: {}, _frameRequest: { abort }, _render: vi.fn() };
    MapLibreMap.prototype.redraw.call(fake);
    expect(fake._render).toHaveBeenCalledTimes(1);
    expect(abort).toHaveBeenCalled();
  });

  it("has a resize that fires no camera events", () => {
    // If _resizeInternal ever starts firing movestart/moveend, every drop in
    // resolution wakes the prefetch and the zoom-ahead mid-gesture.
    expect(typeof MapLibreMap.prototype._resizeInternal).toBe("function");
    const fired = [];
    const fake = {
      _containerDimensions: () => [100, 100],
      _getClampedPixelRatio: () => 1,
      _resizeCanvas() {},
      painter: { resize() {}, overLimit: () => false, context: { gl: { isContextLost: () => false } } },
      _resizeCameraView() {},
      fire: (e) => fired.push(e.type),
    };
    MapLibreMap.prototype._resizeInternal.call(fake);
    expect(fired).toEqual([]);
  });
});
