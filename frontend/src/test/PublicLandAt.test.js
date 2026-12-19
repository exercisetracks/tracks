// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
import { describe, it, expect } from 'vitest';
import { publicLandAt } from '../pages/maps/hooks/usePointInfo';

const forest = { name: 'Example National Forest', land_type: 'National Forest', ownership: 'USFS', min_zoom: 5 };
const wild = { name: 'Example Wilderness', land_type: 'Wilderness Area', ownership: 'USFS', min_zoom: 7 };
const blm = { land_type: 'BLM public land', ownership: 'BLM', min_zoom: 4 };

describe('the public land at a click', () => {
  it('names the forest, not just its type', () => {
    // The panel read only "National Forest": an unnamed piece ranked first.
    const land = publicLandAt([blm, forest]);
    expect(land.name).toBe('Example National Forest');
    expect(land.type).toBe('National Forest');
  });

  it('lists the wilderness first and the forest around it after', () => {
    const land = publicLandAt([forest, wild, { ...forest }]);
    expect(land.areas.map((a) => a.name)).toEqual(['Example Wilderness', 'Example National Forest']);
    expect(land.name).toBe('Example Wilderness');
  });

  it('puts a wilderness inside the forest even when the forest piece is smaller', () => {
    // A wilderness spanning several forests is graded as one large piece,
    // and the forest piece under the click as a small one: ordered by size,
    // the card read "<forest> · in <wilderness>".
    const bigWild = { ...wild, min_zoom: 4 };
    const forestPiece = { ...forest, min_zoom: 9 };
    const land = publicLandAt([forestPiece, bigWild]);
    expect(land.areas.map((a) => a.name)).toEqual(['Example Wilderness', 'Example National Forest']);
    expect(land.type).toBe('Wilderness Area');
  });

  it('puts a monument or recreation area inside the forest, and a wilderness inside those', () => {
    const nra = { name: 'Example Recreation Area', land_type: 'National Recreation Area', ownership: 'USFS', min_zoom: 4 };
    const land = publicLandAt([{ ...forest, min_zoom: 9 }, nra, { ...wild, min_zoom: 4 }]);
    expect(land.areas.map((a) => a.name)).toEqual(['Example Wilderness', 'Example Recreation Area', 'Example National Forest']);
  });

  it('still gives the type and owner of land with no name', () => {
    const land = publicLandAt([blm]);
    expect(land).toEqual({ name: null, type: 'BLM public land', ownership: 'BLM', areas: [] });
  });
});
