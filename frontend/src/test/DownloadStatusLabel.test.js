// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// The map's progress pill names what is running. The long-trail overview,
// built for an hour or more after the basemap is in, was called "Setting up
// map data", and a map that worked read as one still not ready.
import { describe, expect, it } from 'vitest';
import { progressLabel } from '../pages/maps/hooks/useDownloadStatus';

const routes = { id: 'routes', status: 'downloading' };
const overview = { id: 'overview', status: 'downloading' };

describe('the map progress pill', () => {
  it('says long trails are being added when that is all that runs', () => {
    expect(progressLabel([routes], [])).toBe('Adding long trails');
  });

  it('says the map is being set up while the basemap or terrain is still coming', () => {
    expect(progressLabel([overview, routes], [])).toBe('Setting up map data');
  });

  it('says tiles are merging when only an area is being merged', () => {
    expect(progressLabel([], [{ status: 'merging' }])).toBe('Merging map tiles…');
  });
});
