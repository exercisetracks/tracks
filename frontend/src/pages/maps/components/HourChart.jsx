// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// A day's hours as two lines on one chart: temperature in orange, chance of
// rain in blue, each on its own scale, across the panel's width — the phone's
// HourChart. Temperature reads off the left axis, rain off the right, each in
// its line's colour, over the grid every chart here has (design/chartGrid).
//
// Nobody opens this to look up the temperature at 14:00; they open it to find
// the part of the day that is warm and dry, which is a shape, and the shape is
// where the two lines trade off. Temperature is scaled to the day's own range:
// a day between 12° and 19° drawn from freezing is a flat line. Rain is
// 0–100 % as it stands. Hours are in the browser's own clock, 12- or 24-hour;
// the pointer reads out the hour under it, above the chart.
import { useState } from "react";
import { ComposedChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts";
import { CHART_GRID } from "../../../design/chartGrid";
import { CURSOR, niceYTicks } from "../../../components/Charts/fitnessChartData";

const TEMP = "#f97316";
const RAIN = "#3b82f6";
const RAIN_TICKS = [0, 50, 100];
const AXIS = { tickLine: false, axisLine: false };

/** Whether this browser's locale writes times on a 12-hour clock. */
const twelveHour = () => {
  try { return !!new Intl.DateTimeFormat(undefined, { hour: "numeric" }).resolvedOptions().hour12; }
  catch { return true; }
};

/** "3 PM" / "15:00" for an ISO local time; `long` adds minutes on a 12-hour clock. */
export function clockLabel(iso, is24, long = false) {
  const h = Number(String(iso).slice(11, 13));
  if (Number.isNaN(h)) return "";
  if (is24) return `${String(h).padStart(2, "0")}:00`;
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}${long ? ":00" : ""} ${h < 12 ? "AM" : "PM"}`;
}

/**
 * The left axis: round degrees in the unit the panel shows, covering the
 * day's own range. A day of less than 4° is widened to it, or a steady day
 * would draw its wobble as weather.
 */
export function tempAxis(values) {
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi - lo < 4) { hi += 2; lo -= 2; }
  return niceYTicks(lo, hi, 3);
}

export default function HourChart({ hours, temp, imperial = false }) {
  const [at, setAt] = useState(null);
  const pts = hours.filter((h) => h.temp_c != null);
  if (pts.length < 2) return <p className="text-[11px] text-slate-400">No hourly forecast for this day.</p>;
  const is24 = !twelveHour();
  // In the unit the axis is labelled in, so its ticks land on round numbers.
  const data = pts.map((h, i) => ({
    i, t: imperial ? h.temp_c * 9 / 5 + 32 : h.temp_c, rain: h.precip_prob_pct ?? 0,
  }));
  const { ticks, domain } = tempAxis(data.map((d) => d.t));
  const xTicks = [0, Math.round((pts.length - 1) / 2), pts.length - 1];
  const hover = at != null ? pts[at] : null;

  return (
    <div className="relative select-none">
      <div className="flex justify-between text-[10px] mb-0.5">
        <span style={{ color: TEMP }}>Temperature</span>
        {hover ? (
          <span className="tabular-nums text-slate-600 dark:text-slate-300">
            {clockLabel(hover.time, is24, true)} · <span style={{ color: TEMP }}>{temp(hover.temp_c)}</span> · <span style={{ color: RAIN }}>{hover.precip_prob_pct ?? 0}% rain</span>
          </span>
        ) : <span style={{ color: RAIN }}>Chance of rain</span>}
      </div>
      <ResponsiveContainer width="100%" height={110}>
        <ComposedChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}
          onMouseMove={(s) => { const i = Number(s?.activeTooltipIndex); setAt(Number.isFinite(i) ? i : null); }}
          onMouseLeave={() => setAt(null)}>
          <CartesianGrid {...CHART_GRID} />
          <XAxis dataKey="i" type="number" domain={[0, pts.length - 1]} ticks={xTicks} interval={0}
            tick={{ fontSize: 10, fill: "var(--chart-text)" }} {...AXIS}
            tickFormatter={(i) => clockLabel(pts[i]?.time, is24)} />
          <YAxis yAxisId="t" domain={domain} ticks={ticks} width={32}
            tick={{ fontSize: 10, fill: TEMP }} {...AXIS} tickFormatter={(v) => `${Math.round(v)}°`} />
          <YAxis yAxisId="rain" orientation="right" domain={[0, 100]} ticks={RAIN_TICKS} width={34}
            tick={{ fontSize: 10, fill: RAIN }} {...AXIS} tickFormatter={(v) => `${v}%`} />
          {/* The readout is the line above the chart; the tooltip is only the cursor. */}
          <Tooltip content={() => null} cursor={CURSOR} isAnimationActive={false} />
          <Line yAxisId="rain" dataKey="rain" stroke={RAIN} strokeWidth={2} dot={false} activeDot={false}
            type="monotone" isAnimationActive={false} />
          <Line yAxisId="t" dataKey="t" stroke={TEMP} strokeWidth={2} dot={false} activeDot={false}
            type="monotone" isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
