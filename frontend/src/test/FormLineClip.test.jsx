// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The Form line is drawn as raw SVG, which Recharts does not clip. The
// dashboard pins the X axis to its period and its data can start a day before
// it, so on the 30- and 7-day periods the line ran out across the Y axis.
import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';

const AREA = { x: 40, y: 10, width: 300, height: 120 };
vi.mock('recharts', () => ({
  usePlotArea: () => AREA,
  // A day before the period lands left of the plot, as on the dashboard.
  useXAxisScale: () => (ms) => AREA.x + (ms - 1_000) / 10,
  useYAxisScale: () => (v) => 70 - v,
}));

const { ZoneColoredLine } = await import('../components/Charts/fitness/FitnessChartParts');

describe('the Form line', () => {
  it('is clipped to the plot area, so a day before the period stays off the axis', () => {
    const data = [
      { dateMs: 0, tsb: 20 },      // before the period: x = AREA.x - 100
      { dateMs: 1_000, tsb: 18 },
      { dateMs: 2_000, tsb: 12 },
    ];
    const { container } = render(<svg><ZoneColoredLine formData={data} /></svg>);
    const group = container.querySelector('g[clip-path]');
    expect(group).not.toBeNull();
    const id = group.getAttribute('clip-path').match(/url\(#(.+)\)/)[1];
    const rect = container.querySelector(`clipPath[id="${id}"] rect`);
    expect(Number(rect.getAttribute('x'))).toBe(AREA.x);
    expect(Number(rect.getAttribute('width'))).toBe(AREA.width);
    expect(group.querySelectorAll('line').length).toBeGreaterThan(0);
  });
});
