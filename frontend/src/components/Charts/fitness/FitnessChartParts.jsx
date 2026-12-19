// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// FitnessChartParts.jsx
// ───────────────────────────────────────────────────────────────────────────
// Presentational sub-components for FitnessChart.jsx. Each is self-contained and
// receives everything it needs via props (axis maps, the chart's data array, or
// Recharts' tooltip payload) — none of them touch the parent chart's state, so
// pulling them out here introduces no prop-drilling and keeps the main file
// focused on data prep + render wiring.
//
// The two drawn layers are rendered as children of the chart and read its axes
// through Recharts 3's hooks (useXAxisScale, useYAxisScale, usePlotArea);
// Recharts 2 handed them the axis maps through <Customized> instead.
//
//   • ZoneBackgrounds  — Form-zone tint rects drawn as raw SVG (no domain impact)
//   • ZoneColoredLine  — the TSB line, split + recoloured at zone boundaries
//   • InfoTooltip      — the little "?" hover popover used in each chart header
//   • LoadTooltip      — the shared CTL/ATL/TSB hover tooltip
//
// Behaviour is a verbatim lift-out from FitnessChart.jsx.
// ───────────────────────────────────────────────────────────────────────────

import { useId } from "react";
import { usePlotArea, useXAxisScale, useYAxisScale } from "recharts";
import { ZONES, BOUNDARIES, zoneFor, fmt, fmtTooltipDate } from "../fitnessChartData";

// Renders zone background rectangles as raw SVG using the live axis scale.
// Drawing them as raw SVG (instead of ReferenceArea) means these rects can
// NEVER influence the YAxis domain — only the data does.
export function ZoneBackgrounds() {
  const area = usePlotArea();
  const yScale = useYAxisScale();
  if (!area || !yScale) return null;

  const xLeft   = area.x;
  const plotW   = area.width;
  const yTop    = area.y;
  const yBottom = area.y + area.height;

  return (
    <g>
      {ZONES.map(z => {
        const rawTop = isFinite(z.y2) ? yScale(z.y2) ?? yTop : yTop;
        const rawBot = isFinite(z.y1) ? yScale(z.y1) ?? yBottom : yBottom;
        const top = Math.max(yTop, Math.min(yBottom, Math.min(rawTop, rawBot)));
        const bot = Math.max(yTop, Math.min(yBottom, Math.max(rawTop, rawBot)));
        if (bot <= top) return null;
        return (
          <rect key={z.label} x={xLeft} y={top} width={plotW} height={bot - top} fill={z.bg} />
        );
      })}
    </g>
  );
}

// Draws the TSB line as raw SVG <line> elements, splitting each day-to-day
// segment at zone boundaries so each sub-segment is coloured by its own zone.
//
// Clipped to the plot area: the dashboard pins the X axis to its period
// (allowDataOverflow) and its data can start a day before it, and Recharts
// clips only the series it draws itself, so unclipped this line ran out
// across the Y axis on the 30- and 7-day periods.
export function ZoneColoredLine({ formData }) {
  const clipId = `form-clip-${useId().replace(/:/g, "")}`;
  const area = usePlotArea();
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  if (!formData?.length || !area || !xScale || !yScale) return null;

  function px(d) {
    if (d.tsb == null) return null;
    const x = xScale(d.dateMs);
    const y = yScale(d.tsb);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    return { x, y, tsb: d.tsb };
  }

  const segs = [];
  for (let i = 1; i < formData.length; i++) {
    const a = px(formData[i - 1]);
    const b = px(formData[i]);
    if (!a || !b) continue;

    const pts = [{ t: 0, tsb: a.tsb }];
    for (const bound of BOUNDARIES) {
      if ((a.tsb > bound) !== (b.tsb > bound)) {
        const t = (a.tsb - bound) / (a.tsb - b.tsb);
        if (t > 0 && t < 1) pts.push({ t, tsb: bound });
      }
    }
    pts.push({ t: 1, tsb: b.tsb });
    pts.sort((p, q) => p.t - q.t);

    for (let j = 0; j + 1 < pts.length; j++) {
      const p = pts[j], q = pts[j + 1];
      if (q.t - p.t < 1e-9) continue;
      segs.push({
        x1: a.x + p.t * (b.x - a.x), y1: a.y + p.t * (b.y - a.y),
        x2: a.x + q.t * (b.x - a.x), y2: a.y + q.t * (b.y - a.y),
        color: zoneFor((p.tsb + q.tsb) / 2).color,
      });
    }
  }

  return (
    <g clipPath={`url(#${clipId})`}>
      <defs>
        <clipPath id={clipId}>
          <rect x={area.x} y={area.y} width={area.width} height={area.height} />
        </clipPath>
      </defs>
      {segs.map((s, i) => (
        <line key={i} x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2}
          stroke={s.color} strokeWidth={2} strokeLinecap="round" />
      ))}
    </g>
  );
}

// The "?" explainer is the app's shared one; re-exported for the charts that
// import it from here.
export { default as InfoTooltip } from "../../ui/InfoTooltip";

// Shared hover tooltip for both sub-charts: shows the date plus CTL / ATL / TSB
// (coloured by the hovered day's Form zone) and the raw TSS when present.
export const LoadTooltip = ({ active, payload }) => {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload ?? {};
  const d   = Object.fromEntries(payload.map(p => [p.dataKey, p.value]));
  const tsb = row.tsb;
  const z   = zoneFor(tsb);
  return (
    <div className="bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 shadow-lg text-xs pointer-events-none">
      <p className="font-semibold text-slate-700 dark:text-slate-200 mb-1.5">{fmtTooltipDate(row.dateMs)}</p>
      <div className="space-y-0.5">
        <p style={{ color: "#10b981" }}>Fitness (CTL) <strong>{fmt(d.ctl)}</strong></p>
        <p style={{ color: "#a855f7" }}>Fatigue (ATL) <strong>{fmt(d.atl)}</strong></p>
        <p style={{ color: z.color }}>
          Form (TSB) <strong>{fmt(tsb)}</strong>
          <span className="ml-1 opacity-70">— {z.label}</span>
        </p>
        {row.tss > 0 && <p className="text-slate-400 pt-0.5">TSS {fmt(row.tss, 0)}</p>}
      </div>
    </div>
  );
};
