// The map of the Insights screen: crowding as a coloured surface, with lanes, places and targets.
import type * as maplibregl from 'maplibre-gl';
import type { Insights } from './api';
import { Chart, COLOURS } from './chart';
import { rtl } from './language';

export type Surface = 'all' | 'moving' | 'standing' | 'occupied' | 'seen';
export interface Shown { lanes: boolean; places: boolean; targets: boolean; gaps: boolean }

const EMPTY: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };
/** From few targets to many, as in the written report. What is many stands out most from the map: dark on the light one, bright on the dark one. */
export const RAMP = {
  light: [[253, 231, 200], [250, 190, 130], [236, 130, 92], [196, 68, 86], [125, 28, 86], [58, 12, 62]],
  dark: [[118, 34, 92], [170, 48, 92], [224, 78, 78], [255, 122, 60], [255, 178, 56], [255, 243, 200]],
} as const;
const FONT = ['Noto Sans Medium'];
/** The letters of the map have no Hebrew, so there "Lane A" is only A. */
const NAME = rtl ? ['slice', ['get', 'name'], ['+', ['index-of', ' ', ['get', 'name']], 1]] : ['get', 'name'];
const HALO = { 'text-color': '#ffffff', 'text-halo-color': '#0c1b2e', 'text-halo-width': 2 };
const nothing = () => undefined;

export class InsightMap extends Chart {
  private canvas = document.createElement('canvas');

  constructor(host: HTMLElement, private readonly theme: 'light' | 'dark', moved: (at: maplibregl.LngLat, metres: number) => void) {
    super(host, theme, { target: nothing, ais: nothing, image: nothing, found: nothing, area: nothing, line: nothing, outline: nothing, moved });
    this.map.addImage('insight-target', arrow(), { pixelRatio: 2 });
    this.when(() => {
      this.map.addSource('insights', { type: 'geojson', data: EMPTY });
      const line = COLOURS[theme].ink;
      const of = (kind: string): maplibregl.FilterSpecification => ['==', ['get', 'kind'], kind];
      const add = (layer: Omit<maplibregl.LayerSpecification, 'source'>) => this.map.addLayer({ ...layer, source: 'insights' } as maplibregl.LayerSpecification, 'chosen');
      add({ id: 'in-area', type: 'line', filter: of('area'), paint: { 'line-color': line, 'line-width': 2 } } as never);
      add({ id: 'in-lane', type: 'fill', filter: of('lane'), paint: { 'fill-color': '#0b6463', 'fill-opacity': 0.22 } } as never);
      add({ id: 'in-gap', type: 'line', filter: of('gap'), paint: { 'line-color': line, 'line-width': 2, 'line-dasharray': [2, 1.5] } } as never);
      add({ id: 'in-place', type: 'line', filter: of('place'), paint: { 'line-color': theme === 'dark' ? '#ffd98a' : '#7a4a00', 'line-width': 2.5 } } as never);
      add({ id: 'in-stand', type: 'circle', filter: ['all', of('target'), ['!', ['get', 'moving']]], paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 7, 1.6, 12, 4.5], 'circle-color': '#10213a', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 1 } } as never);
      add({ id: 'in-move', type: 'symbol', filter: ['all', of('target'), ['get', 'moving']], layout: { 'icon-image': 'insight-target', 'icon-rotate': ['coalesce', ['get', 'course'], 0], 'icon-rotation-alignment': 'map', 'icon-allow-overlap': true, 'icon-size': ['interpolate', ['linear'], ['zoom'], 7, 0.4, 12, 1] } } as never);
      add({ id: 'in-lane-edge', type: 'line', filter: of('lane-line'), paint: { 'line-color': '#ffffff', 'line-width': 6 } } as never);
      add({ id: 'in-lane-line', type: 'line', filter: ['all', of('lane-line'), ['==', ['get', 'strength'], 'clear']], paint: { 'line-color': '#0b6463', 'line-width': 3.5 } } as never);
      add({ id: 'in-lane-maybe', type: 'line', filter: ['all', of('lane-line'), ['!=', ['get', 'strength'], 'clear']], paint: { 'line-color': '#0b6463', 'line-width': 3.5, 'line-dasharray': [2, 1.5] } } as never);
      add({ id: 'in-lane-way', type: 'symbol', filter: of('lane-line'), layout: { 'symbol-placement': 'line', 'symbol-spacing': 90, 'icon-image': 'insight-target', 'icon-rotate': 90, 'icon-allow-overlap': true } } as never);
      add({ id: 'in-lane-name', type: 'symbol', filter: of('lane-line'), layout: { 'symbol-placement': 'line-center', 'text-field': NAME, 'text-font': FONT, 'text-size': 14, 'text-offset': [0, -1.2], 'text-allow-overlap': true }, paint: HALO } as never);
      add({ id: 'in-place-name', type: 'symbol', filter: of('place'), layout: { 'text-field': NAME, 'text-font': FONT, 'text-size': 14, 'text-allow-overlap': true }, paint: HALO } as never);
      add({ id: 'in-gap-name', type: 'symbol', filter: of('gap'), minzoom: 9, layout: { 'symbol-placement': 'line-center', 'text-field': ['concat', ['to-string', ['/', ['round', ['/', ['get', 'metres'], 100]], 10]], ' km'], 'text-font': FONT, 'text-size': 12, 'text-offset': [0, -0.8] }, paint: HALO } as never);
    });
  }

  /** Goes to the area too, unless the numbers of the same area were only brought up to date. */
  setInsights(found: Insights, go = true) {
    this.when(() => {
      this.source('insights').setData(found.shapes as unknown as GeoJSON.FeatureCollection);
      const { west, south, east, north } = found.grid;
      if (go) this.map.fitBounds([west, south, east, north], { padding: { top: 70, bottom: 60, left: 30, right: 30 }, animate: false });
    });
  }

  /** Frames one target, from far enough to see where in the area it is. */
  point(target: GeoJSON.Feature<GeoJSON.Point> | undefined) {
    this.mark(target);
    if (target) this.when(() => this.map.jumpTo({ center: target.geometry.coordinates as [number, number], zoom: 9.5 }));
  }

  /** Colours the surface. Places with nothing stay clear, so that the map shows through. */
  setSurface(found: Insights, name: Surface, most: number) {
    this.when(() => {
      const { grid } = found;
      if (this.map.getLayer('in-heat')) this.map.removeLayer('in-heat');
      if (this.map.getSource('in-heat')) this.map.removeSource('in-heat');
      this.canvas.width = grid.columns;
      this.canvas.height = grid.rows;
      const c = this.canvas.getContext('2d')!;
      const pixels = c.createImageData(grid.columns, grid.rows);
      grid[name].forEach((value, i) => {
        if (value === null || value <= 0.02 * most) return;
        pixels.data.set([...colour(value / most, this.theme), 215], i * 4);
      });
      c.putImageData(pixels, 0, 0);
      this.map.addSource('in-heat', {
        type: 'canvas', canvas: this.canvas, animate: false,
        coordinates: [[grid.west, grid.north], [grid.east, grid.north], [grid.east, grid.south], [grid.west, grid.south]],
      });
      this.map.addLayer({ id: 'in-heat', type: 'raster', source: 'in-heat', paint: { 'raster-fade-duration': 0 } }, 'world-border');
    });
  }

  show({ lanes, places, targets, gaps }: Shown) {
    this.when(() => {
      for (const [on, ids] of [
        [lanes, ['in-lane', 'in-lane-edge', 'in-lane-line', 'in-lane-maybe', 'in-lane-way', 'in-lane-name']],
        [places, ['in-place', 'in-place-name']], [targets, ['in-stand', 'in-move']], [gaps, ['in-gap', 'in-gap-name']],
      ] as const) for (const id of ids) this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    });
  }
}

export function colour(share: number, theme: 'light' | 'dark'): [number, number, number] {
  const ramp = RAMP[theme];
  const at = Math.min(1, Math.max(0, share)) * (ramp.length - 1);
  const low = Math.min(ramp.length - 2, Math.floor(at));
  return [0, 1, 2].map((k) => ramp[low]![k]! + (at - low) * (ramp[low + 1]![k]! - ramp[low]![k]!)) as [number, number, number];
}

/** A small target that points up. */
function arrow(): ImageData {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 40;
  const c = canvas.getContext('2d')!;
  c.translate(20, 20);
  c.moveTo(0, -16); c.lineTo(10, 14); c.lineTo(0, 8); c.lineTo(-10, 14); c.closePath();
  c.lineWidth = 5; c.strokeStyle = '#ffffff'; c.stroke();
  c.fillStyle = '#0b6463'; c.fill();
  return c.getImageData(0, 0, 40, 40);
}
