// The map itself: MapLibre with only local data. React tells it what to show.
import * as maplibregl from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import { api, SIGNED, type FoundImage, type Image, type Line, type Orthophoto, type Polygon, type Ring } from './api';
import { boxOnMap, heads, isKept } from './boxes';
import type { Targets } from './state';
import { SATELLITE, STATE } from './text';

maplibregl.setWorkerUrl(workerUrl);

export type Tool = 'move' | 'area' | 'ruler' | 'target';
export type LayerName = 'picture' | 'footprints' | 'targets' | 'removed' | 'fixed' | 'hidden' | 'orthophotos' | 'ais' | 'seamarks' | 'background';
/** Each from -100 to 100. */
export interface Adjustment { brightness: number; contrast: number; saturation: number }
export type Layers = Record<LayerName, { on: boolean; strength: number }>;

/** The land and the water must be the same as LAND_COLOURS in the service's tiles.py. */
export const COLOURS = {
  light: { water: '#cfe8f4', land: '#f8d682', border: '#8a6a24', ink: '#33260a', halo: '#ffffffcc', sea: '#2a6388', group: '#f8d682', chosen: '#d4168a' },
  dark: { water: '#0b3a42', land: '#4d1a3a', border: '#a34a5a', ink: '#ffe3c4', halo: '#06222bcc', sea: '#7fd8cb', group: '#ffb238', chosen: '#ff6a45' },
};
const LAYERS: Record<LayerName, string[]> = {
  background: ['world-land', 'coast', 'world-lake', 'world-border', 'world-place', 'world-sea'],
  fixed: ['fixed'],
  hidden: ['hidden', 'hidden-edge'],
  orthophotos: [], // one for each picture
  seamarks: ['seamarks'],
  picture: ['picture'],
  footprints: ['footprint', 'footprint-chosen', 'footprint-name'],
  ais: ['ais', 'ais-name'],
  targets: ['wakes', 'outlines', 'groups', 'group-count', 'targets'],
  removed: ['removed'],
};
/** What may cover a target. */
const MARKS = [...LAYERS.targets, ...LAYERS.removed, ...LAYERS.fixed, ...LAYERS.ais, 'chosen', 'boxes-edge', 'boxes', 'boxes-guessed'];
const EMPTY: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };
const FONT = ['Noto Sans Medium'];
/** Below this zoom, near targets are drawn as one group. */
const GROUPED_UNTIL = 9;
const CLOSE = 14.3; // about 3 km across
const BOXES_FROM = 12.5;

// Kept when the operator leaves the map and comes back.
let lastView: { center: maplibregl.LngLatLike; zoom: number } = { center: [48, 23], zoom: 3.4 };

export interface Heard {
  target: (id: string | null) => void;
  ais: (key: string) => void;
  image: (id: string) => void;
  found: (id: string) => void;
  area: (area: Polygon) => void;
  line: (line: Line) => void;
  outline: (outline: Ring) => void;
  moved: (at: maplibregl.LngLat, metresPerPixel: number) => void;
}

export class Chart {
  protected map: maplibregl.Map;
  private tool: Tool = 'move';
  private ready = false;
  private waiting: (() => void)[] = [];
  private picture = '';
  private lies = ''; // where that picture is, which geo-registration changes
  private photos: string[] = [];
  private auto = false;
  private stretch = ''; // how the service shows the picture while `auto` is on
  private asked = new AbortController();
  private from: maplibregl.LngLat | null = null;
  private area: Polygon | null = null;
  private corners: [number, number][] = []; // of an area that is being drawn, one click each
  private ending = false; // the double click that ends an area must not zoom the map
  private held = -1; // the corner of the area that is being moved
  private targetIs: 'line' | 'area' = 'line'; // how a target is drawn

  private boxes = false;
  private targetsNow: { all: Targets; chosen: string | null } = { all: EMPTY as Targets, chosen: null };

  /** With `at` it is a small map around this place, which does not remember where it was. */
  constructor(host: HTMLElement, theme: 'light' | 'dark', heard: Heard, private readonly at?: [number, number]) {
    const c = COLOURS[theme];
    this.map = new maplibregl.Map({
      container: host,
      transformRequest: (url) => {
        if (!url.startsWith(`${location.origin}/api/`)) return { url };
        const stretched = this.stretch && url.includes(`/api/images/${this.picture}/`);
        return { url: stretched ? `${url}&stretch=${this.stretch}` : url, headers: SIGNED };
      },
      ...(at ? { center: at, zoom: CLOSE } : lastView),
      keyboard: !at, // the arrow keys go from target to target there
      minZoom: 1,
      maxZoom: 19,
      attributionControl: false,
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      fadeDuration: 0,
      style: {
        version: 8,
        glyphs: `${location.origin}/fonts/{fontstack}/{range}.pbf`,
        sources: {
          world: { type: 'geojson', data: `${location.origin}/api/background` },
          coast: { type: 'raster', tiles: [`${location.origin}/api/land/${theme}/{z}/{x}/{y}`], tileSize: 512, minzoom: 5, maxzoom: 12 },
          footprints: { type: 'geojson', data: EMPTY },
          targets: { type: 'geojson', data: EMPTY, cluster: true, clusterMaxZoom: GROUPED_UNTIL - 1, clusterRadius: 45 },
          removed: { type: 'geojson', data: EMPTY },
          fixed: { type: 'geojson', data: EMPTY },
          hidden: { type: 'geojson', data: EMPTY },
          found: { type: 'geojson', data: EMPTY },
          wakes: { type: 'geojson', data: EMPTY },
          outlines: { type: 'geojson', data: EMPTY },
          ais: { type: 'geojson', data: EMPTY },
          chosen: { type: 'geojson', data: EMPTY },
          boxes: { type: 'geojson', data: EMPTY },
          drawing: { type: 'geojson', data: EMPTY },
        },
        layers: [
          { id: 'water', type: 'background', paint: { 'background-color': c.water } },
          { id: 'world-land', type: 'fill', source: 'world', filter: ['==', ['get', 'kind'], 'land'], paint: { 'fill-color': c.land } },
          { id: 'world-lake', type: 'fill', source: 'world', filter: ['==', ['get', 'kind'], 'lake'], paint: { 'fill-color': c.water } },
          { id: 'coast', type: 'raster', source: 'coast', minzoom: 5, paint: { 'raster-fade-duration': 0, 'raster-resampling': 'nearest' } },
          { id: 'world-border', type: 'line', source: 'world', filter: ['==', ['get', 'kind'], 'border'], paint: { 'line-color': c.border, 'line-dasharray': [3, 2] } },
          {
            id: 'world-sea', type: 'symbol', source: 'world',
            filter: ['all', ['==', ['get', 'kind'], 'sea'], ['<=', ['get', 'scalerank'], ['+', ['zoom'], 0]]],
            layout: { 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Regular'], 'text-size': 13, 'text-letter-spacing': 0.1, 'text-max-width': 7 },
            paint: { 'text-color': c.sea },
          },
          {
            id: 'world-place', type: 'symbol', source: 'world',
            filter: ['all', ['==', ['get', 'kind'], 'place'], ['<=', ['get', 'scalerank'], ['+', ['zoom'], -2]]],
            layout: { 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Regular'], 'text-size': 12.5, 'symbol-sort-key': ['get', 'scalerank'] },
            paint: { 'text-color': c.ink, 'text-halo-color': c.halo, 'text-halo-width': 1.5 },
          },
          { id: 'hidden', type: 'fill', source: 'hidden', paint: { 'fill-pattern': 'stripes' } },
          { id: 'hidden-edge', type: 'line', source: 'hidden', paint: { 'line-color': '#ffffff', 'line-width': 1.5 } },
          { id: 'footprint-area', type: 'fill', source: 'footprints', paint: { 'fill-opacity': 0 } },
          {
            id: 'footprint', type: 'line', source: 'footprints',
            paint: { 'line-color': ['get', 'colour'], 'line-width': 2 },
          },
          { id: 'footprint-chosen', type: 'line', source: 'footprints', filter: ['get', 'chosen'], paint: { 'line-color': c.chosen, 'line-width': 3.5 } },
          { id: 'found-area', type: 'fill', source: 'found', paint: { 'fill-color': '#56c7ff', 'fill-opacity': ['case', ['get', 'pointed'], 0.25, ['get', 'ticked'], 0.12, 0] } },
          { id: 'found', type: 'line', source: 'found', paint: { 'line-color': '#56c7ff', 'line-dasharray': [3, 2], 'line-width': ['case', ['get', 'pointed'], 3.5, ['get', 'ticked'], 2.5, 1] } },
          {
            id: 'footprint-name', type: 'symbol', source: 'footprints',
            layout: {
              'symbol-placement': 'line', 'text-field': ['get', 'label'], 'text-font': FONT, 'text-size': 13, 'text-offset': [0, 0.9],
            },
            paint: { 'text-color': '#ffffff', 'text-halo-color': '#0c1b2e', 'text-halo-width': 2 },
          },
          { id: 'fixed', type: 'symbol', source: 'fixed', minzoom: 5, layout: { 'icon-image': 'fixed', 'icon-allow-overlap': true, 'icon-size': ['interpolate', ['linear'], ['zoom'], 5, 0.4, 11, 1] } },
          { id: 'removed', type: 'symbol', source: 'removed', layout: { 'icon-image': 'removed', 'icon-allow-overlap': true } },
          { id: 'wakes', type: 'line', source: 'wakes', minzoom: 9, paint: { 'line-color': '#8ff0cf', 'line-width': 2, 'line-dasharray': [2, 2] } },
           { id: 'outlines', type: 'line', source: 'outlines', minzoom: GROUPED_UNTIL, paint: { 'line-color': ['get', 'colour'], 'line-width': 2 } },
          { id: 'ais', type: 'symbol', source: 'ais', minzoom: 7, layout: { 'icon-image': ['get', 'sign'], 'icon-allow-overlap': true, 'icon-rotate': ['get', 'turn'], 'icon-rotation-alignment': 'map', 'icon-size': ['interpolate', ['linear'], ['zoom'], 7, 0.5, 12, 1] } },
          { id: 'ais-name', type: 'symbol', source: 'ais', minzoom: 12, layout: { 'text-field': ['get', 'mmsi'], 'text-font': FONT, 'text-size': 12, 'text-offset': [0, 1.3], 'text-optional': true }, paint: { 'text-color': '#ffffff', 'text-halo-color': '#0c1b2e', 'text-halo-width': 1.5 } },
          { id: 'groups', type: 'circle', source: 'targets', filter: ['has', 'point_count'], paint: { 'circle-color': c.group, 'circle-radius': ['step', ['get', 'point_count'], 15, 10, 19, 100, 24], 'circle-stroke-color': '#10213a', 'circle-stroke-width': 1.5 } },
          { id: 'group-count', type: 'symbol', source: 'targets', filter: ['has', 'point_count'], layout: { 'text-field': ['get', 'point_count_abbreviated'], 'text-font': FONT, 'text-size': 13, 'text-allow-overlap': true }, paint: { 'text-color': '#10213a' } },
          { id: 'targets', type: 'symbol', source: 'targets', filter: ['!', ['has', 'point_count']], layout: { 'icon-image': ['get', 'sign'], 'icon-allow-overlap': true, 'icon-rotate': ['get', 'turn'], 'icon-rotation-alignment': 'map' } },
          { id: 'chosen', type: 'symbol', source: 'chosen', layout: { 'icon-image': 'chosen', 'icon-allow-overlap': true } },
          { id: 'boxes-edge', type: 'line', source: 'boxes', paint: { 'line-color': '#0c1b2e', 'line-width': 4 } },
          { id: 'boxes', type: 'line', source: 'boxes', filter: ['get', 'sure'], paint: { 'line-color': ['get', 'colour'], 'line-width': 2 } },
          { id: 'boxes-guessed', type: 'line', source: 'boxes', filter: ['!', ['get', 'sure']], paint: { 'line-color': ['get', 'colour'], 'line-width': 2, 'line-dasharray': [2, 1.5] } },
          { id: 'drawn-area', type: 'fill', source: 'drawing', filter: ['==', ['geometry-type'], 'Polygon'], paint: { 'fill-color': '#f4c59d', 'fill-opacity': 0.12 } },
          { id: 'drawn-corner', type: 'circle', source: 'drawing', filter: ['!', ['has', 'label']], paint: { 'circle-color': '#ffffff', 'circle-radius': 4.5, 'circle-stroke-color': '#f08a3c', 'circle-stroke-width': 2 } },
          { id: 'drawn-line', type: 'line', source: 'drawing', paint: { 'line-color': '#f08a3c', 'line-width': 2.5 } },
          { id: 'drawn-label', type: 'symbol', source: 'drawing', filter: ['has', 'label'], layout: { 'symbol-placement': 'line-center', 'text-field': ['get', 'label'], 'text-font': FONT, 'text-size': 15, 'text-offset': [0, -0.9], 'text-allow-overlap': true }, paint: { 'text-color': '#ffffff', 'text-halo-color': '#0c1b2e', 'text-halo-width': 2 } },
        ],
      },
    });
    this.map.touchZoomRotate.disableRotation();
    for (const [name, sign] of Object.entries(signs())) this.map.addImage(name, sign, { pixelRatio: 2 });
    this.map.once('load', () => {
      this.ready = true;
      for (const step of this.waiting.splice(0)) step();
    });
    this.listen(heard);
  }

  close() {
    if (!this.at) lastView = { center: this.map.getCenter(), zoom: this.map.getZoom() };
    this.asked.abort();
    this.map.remove();
  }

  protected when(step: () => void) {
    if (this.ready) step();
    else this.waiting.push(step);
  }

  protected source(name: string) {
    return this.map.getSource(name) as maplibregl.GeoJSONSource;
  }

  /** Whether the tool draws corner by corner, and not a line. */
  private get cornering() {
    return this.tool === 'area' || (this.tool === 'target' && this.targetIs === 'area');
  }

  private listen(heard: Heard) {
    const map = this.map;
    const measure = (at: maplibregl.LngLat) => {
      const wide = 156543.034 * Math.cos((map.getCenter().lat * Math.PI) / 180) / 2 ** map.getZoom() / 2;
      heard.moved(at, wide);
    };
    map.on('moveend', () => { if (this.auto) this.fit(); });
    map.on('move', () => measure(map.getCenter()));
    map.once('load', () => measure(map.getCenter()));
    map.on('mousedown', (event) => {
      this.ending = this.tool !== 'move';
      if (this.tool === 'move' || event.originalEvent.button !== 0) return;
      event.preventDefault(); // the map stays where it is while drawing
      this.held = this.tool === 'area' && !this.corners.length ? this.cornerAt(event.point) : -1;
      this.from = event.lngLat;
    });
    map.on('mousemove', (event) => {
      measure(event.lngLat);
      if (this.held >= 0) this.showDrawn(this.moved(event.lngLat));
      else if (this.corners.length) this.showCorners(event.lngLat);
      else if (this.from) this.draw(this.from, event.lngLat);
      else if (this.tool === 'move') {
        const over = this.hit(event.point);
        map.getCanvas().style.cursor = over ? 'pointer' : '';
      }
    });
    map.on('mouseup', (event) => {
      const from = this.from;
      this.from = null;
      if (!from) return;
      const start = map.project(from);
      const small = Math.hypot(start.x - event.point.x, start.y - event.point.y) < 6;
      if (this.held >= 0) {
        const area = this.moved(event.lngLat);
        this.held = -1;
        heard.area(area);
      } else if (this.cornering && !small && !this.corners.length) this.end(box(from, event.lngLat), heard);
      else if (this.cornering) this.addCorner(event, heard);
      if (this.tool !== 'target' || this.cornering) return;
      this.setTool('target', this.area); // the line goes, and the next target can be drawn
      if (!small) heard.line({ start: [from.lng, from.lat], end: [event.lngLat.lng, event.lngLat.lat] });
    });
    map.on('dblclick', (event) => { if (this.ending) event.preventDefault(); });
    map.on('click', (event) => {
      if (this.tool !== 'move') return;
      const over = this.hit(event.point);
      if (over?.properties.point_count) {
        const at = (over.geometry as GeoJSON.Point).coordinates as [number, number];
        void this.source('targets').getClusterExpansionZoom(over.properties.cluster_id).then((zoom) => map.easeTo({ center: at, zoom: zoom + 0.5 }));
      } else if (over?.layer.id === 'ais') heard.ais(over.properties.key);
      else if (over) heard.target(over.properties.id);
      else {
        heard.target(null);
        const [found] = map.queryRenderedFeatures(event.point, { layers: ['found-area'] });
        if (found) return heard.found(found.properties.id);
        const [image] = map.queryRenderedFeatures(event.point, { layers: ['footprint-area'] });
        if (image) heard.image(image.properties.id);
      }
    });
  }

  /** The corner of the finished area under the pointer, or -1. */
  private cornerAt(at: maplibregl.Point): number {
    const ring = this.area?.coordinates[0]!.slice(1) ?? [];
    return ring.findIndex((c) => near(this.map.project(c), at));
  }

  private moved(to: maplibregl.LngLat): Polygon {
    const ring = this.area!.coordinates[0]!.slice(1);
    ring[this.held] = [to.lng, to.lat];
    return closed(ring);
  }

  /** Clicks set corners. A double click, or a click on the first corner, ends the area. */
  private addCorner(event: maplibregl.MapMouseEvent, heard: Heard) {
    const { corners } = this;
    const [first, last] = [corners[0], corners.at(-1)];
    const again = last && near(this.map.project(last), event.point);
    if (corners.length > 2 && (again || near(this.map.project(first!), event.point))) {
      this.corners = [];
      this.end(closed(corners), heard);
    } else if (!again) {
      corners.push([event.lngLat.lng, event.lngLat.lat]);
      this.showCorners(event.lngLat);
    }
  }

  private end(area: Polygon, heard: Heard) {
    if (this.tool === 'area') return heard.area(area);
    this.setTool('target', this.area); // the outline goes, and the next target can be drawn
    heard.outline(area.coordinates[0]!.slice(1));
  }

  private showCorners(to: maplibregl.LngLat) {
    const line = [...this.corners, [to.lng, to.lat]];
    this.showDrawn({ type: 'LineString', coordinates: line });
  }

  private showDrawn(geometry: GeoJSON.Geometry) {
    this.source('drawing').setData({ type: 'Feature', properties: {}, geometry });
  }

  private hit(at: maplibregl.Point) {
    if (!this.ready) return undefined;
    const near: [maplibregl.PointLike, maplibregl.PointLike] = [[at.x - 4, at.y - 4], [at.x + 4, at.y + 4]];
    return this.map.queryRenderedFeatures(near, { layers: ['targets', 'groups', 'removed', 'ais'] })[0];
  }

  private draw(a: maplibregl.LngLat, b: maplibregl.LngLat) {
    if (this.cornering) this.source('drawing').setData({ type: 'Feature', properties: {}, geometry: box(a, b) });
    else {
      const metres = a.distanceTo(b);
      const label = metres < 1000 ? `${metres.toFixed(0)} m` : `${(metres / 1000).toFixed(2)} km`;
      this.source('drawing').setData({ type: 'Feature', properties: { label }, geometry: { type: 'LineString', coordinates: [a.toArray(), b.toArray()] } });
    }
  }

  setTool(tool: Tool, area: Polygon | null, targetIs = this.targetIs) {
    this.tool = tool;
    this.targetIs = targetIs;
    this.area = area;
    this.corners = [];
    this.from = null;
    this.held = -1;
    this.when(() => {
      this.map.getCanvas().style.cursor = tool === 'move' ? '' : 'crosshair';
      this.source('drawing').setData(area ? { type: 'Feature', properties: {}, geometry: area } : EMPTY);
    });
  }

  /** Without `marks`, nothing is drawn over the targets. */
  setLayers(layers: Layers, marks: boolean) {
    this.showMarks(true);
    this.when(() => {
      for (const [name, { on, strength }] of Object.entries(layers) as [LayerName, Layers[LayerName]][]) {
        for (const id of name === 'orthophotos' ? this.photos : LAYERS[name]) {
          const layer = this.map.getLayer(id);
          if (!layer) continue;
          this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
          for (const part of { fill: ['fill'], line: ['line'], raster: ['raster'], circle: ['circle', 'circle-stroke'], symbol: ['icon', 'text'] }[layer.type as string] ?? [])
            this.map.setPaintProperty(id, `${part}-opacity` as 'fill-opacity', strength);
        }
      }
    });
    if (!marks) this.showMarks(false);
  }

  showMarks(on: boolean) {
    this.when(() => { for (const id of MARKS) this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); });
  }

  setImages(images: Image[], chosen: string | null, percent: (id: string) => string) {
    this.when(() => this.source('footprints').setData({
      type: 'FeatureCollection',
      features: images.map((image) => ({
        type: 'Feature',
        geometry: image.footprint as unknown as GeoJSON.Polygon,
        properties: {
          id: image.id,
          chosen: image.id === chosen,
          colour: STATE_COLOUR[image.state],
          label: `${SATELLITE[image.satellite]} ${image.time_utc.slice(0, 10)}: ${STATE[image.state].name}${percent(image.id)}`,
        },
      })),
    }));
  }

  /** Shows one image in full detail. */
  setPicture(image: Image | undefined, view: string) {
    this.when(() => {
      this.source('hidden').setData(image?.hidden ? { type: 'Feature', properties: {}, geometry: image.hidden.outline as unknown as GeoJSON.MultiPolygon } : EMPTY);
      const wanted = image && image.views.includes(view) ? `${image.id}/tiles/${view}` : '';
      const lies = wanted && String((image!.footprint as unknown as GeoJSON.Polygon).coordinates[0]?.[0]);
      if (wanted !== this.picture || lies !== this.lies) {
        this.lies = lies;
        if (this.map.getLayer('picture')) this.map.removeLayer('picture');
        if (this.map.getSource('picture')) this.map.removeSource('picture');
        this.picture = wanted;
        this.stretch = '';
        if (wanted) {
          this.map.addSource('picture', {
            type: 'raster', tileSize: 512, maxzoom: 15, bounds: bounds(image!),
            tiles: [`${location.origin}/api/images/${wanted}/{z}/{x}/{y}?at=${lies}`],
          });
          this.map.addLayer({ id: 'picture', type: 'raster', source: 'picture', paint: { 'raster-fade-duration': 0 } }, 'hidden');
          this.fit();
        }
        if (this.boxes) this.drawBoxes();
      }
    });
  }

  /** Shows the picture at its best for the part that is in sight, and again after each move. */
  setAuto(on: boolean) {
    this.auto = on;
    this.when(() => this.fit());
  }

  private fit() {
    this.asked.abort();
    const show = (stretch: string) => {
      if (stretch === this.stretch || !this.map.getSource('picture')) return;
      this.stretch = stretch;
      this.map.refreshTiles('picture');
    };
    if (!this.auto) return show('');
    if (!this.picture) return;
    const asked = this.asked = new AbortController();
    const seen = this.map.getBounds();
    api.levels(this.picture.replace('/tiles/', '/levels/'), [seen.getWest(), seen.getSouth(), seen.getEast(), seen.getNorth()], asked.signal)
      .then((levels) => { if (levels && !asked.signal.aborted) show(levels.stretch); }, () => undefined); // it stays as it was
  }

  /** The operator's own adjustment, on top of the automatic one. The graphics card does it. */
  adjust({ brightness, contrast, saturation }: Adjustment) {
    this.when(() => {
      if (!this.map.getLayer('picture')) return;
      // The dark and bright ends may lie outside 0 to 1, which MapLibre draws but does not expect.
      const [half, middle] = [2 ** (contrast / 40) / 2, 0.5 + brightness / 200];
      this.map.setPaintProperty('picture', 'raster-brightness-min', middle - half, { validate: false });
      this.map.setPaintProperty('picture', 'raster-brightness-max', middle + half, { validate: false });
      this.map.setPaintProperty('picture', 'raster-saturation', saturation / 100);
    });
  }

  /** The operator's own pictures, over the map background and under the satellite image. */
  setOrthophotos(photos: Orthophoto[]) {
    this.when(() => {
      for (const id of this.photos) {
        this.map.removeLayer(id);
        this.map.removeSource(id);
      }
      this.photos = photos.map(({ id, bounds }) => {
        const name = `photo-${id}`;
        this.map.addSource(name, {
          type: 'raster', tileSize: 512, maxzoom: 19, bounds: bounds as [number, number, number, number],
          tiles: [`${location.origin}/api/orthophotos/${id}/tiles/{z}/{x}/{y}`],
        });
        this.map.addLayer({ id: name, type: 'raster', source: name, paint: { 'raster-fade-duration': 0 } }, 'world-border');
        return name;
      });
    });
  }

  /** Outlines of images that the online search or the catalog found. */
  setFound(found: Pick<FoundImage, 'id' | 'footprint'>[], ticked: Set<string>, pointed: string | null) {
    this.when(() => this.source('found').setData({
      type: 'FeatureCollection',
      features: found.map((f) => ({
        type: 'Feature',
        geometry: f.footprint as unknown as GeoJSON.Polygon,
        properties: { id: f.id, ticked: ticked.has(f.id), pointed: f.id === pointed },
      })),
    }));
  }

  /** Online maps in place of the background, and sea marks. The service fetches them. */
  setOnlineMaps(base: 'satellite' | 'streets' | { source: string; deepest: number } | null, seamarks: boolean) {
    this.when(() => {
      for (const [id, name, under] of [['online', base, 'world-border'], ['seamarks', seamarks ? 'seamarks' : null, 'hidden']] as const) {
        if (this.map.getLayer(id)) this.map.removeLayer(id);
        if (this.map.getSource(id)) this.map.removeSource(id);
        if (!name) continue;
        const [path, maxzoom] = typeof name === 'object' ? [`sources/${name.source}/tiles`, name.deepest] : [`online-maps/${name}`, DEEPEST[name]];
        this.map.addSource(id, { type: 'raster', tileSize: 256, maxzoom, tiles: [`${location.origin}/api/${path}/{z}/{x}/{y}`] });
        // Under the orthophotos, which are the operator's own.
        this.map.addLayer({ id, type: 'raster', source: id, paint: { 'raster-fade-duration': 0 } }, id === 'online' ? (this.photos[0] ?? under) : under);
      }
    });
  }

  showArea(area: Polygon) {
    this.when(() => this.map.fitBounds(around(area.coordinates[0]!), { padding: 60, animate: false }));
  }

  /** AIS targets where they should be in the images. The mark points where the target goes. */
  setAis(ais: Targets) {
    this.when(() => this.source('ais').setData({
      type: 'FeatureCollection',
      features: ais.features.map((target) => {
        const p = target.properties!;
        const goes = p.course !== null && (p.speed ?? 0) >= 1;
        const kind = p.state === 'missed' ? 'missed' : p.state === 'rejected' ? 'false' : 'known';
        return { ...target, properties: { ...p, key: aisKey(p), turn: goes ? p.course : 0, sign: `ais-${kind}-${goes ? 'goes' : 'waits'}` } };
      }),
    }));
  }

  /** Puts the frame of the chosen target around something else. */
  mark(feature: GeoJSON.Feature | undefined) {
    this.when(() => this.source('chosen').setData(feature ?? EMPTY));
  }

  loadWakes() {
    this.when(() => this.source('wakes').setData(`${location.origin}/api/wakes`));
  }

  /** Shows the wakes of one image or of one target, or with null all. */
  onlyWakesOf(ids: string[] | null, of: 'image' | 'target' = 'image') {
    this.when(() => this.map.setFilter('wakes', ids && ['in', ['get', of], ['literal', ids]]));
  }

  loadFixed() {
    this.when(() => this.source('fixed').setData(`${location.origin}/api/fixed-objects`));
  }

  setTargets(targets: Targets, chosen: string | null) {
    this.targetsNow = { all: targets, chosen };
    this.when(() => {
      const kept = targets.features.filter(isKept);
      const left = targets.features.filter((target) => !isKept(target));
      this.source('targets').setData({
        type: 'FeatureCollection',
        features: kept.map((target) => {
          const p = target.properties!;
          const state = p.review === 'unreviewed' ? 'waiting' : 'accepted';
          const sign = heads(p) ? `${state}-goes` : p.source === 'manual' ? 'manual' : state;
          return { ...target, properties: { ...p, sign, turn: heads(p) ? p.heading : 0 } };
        }),
      });
      this.source('removed').setData({ type: 'FeatureCollection', features: left });
      this.source('outlines').setData({
        type: 'FeatureCollection',
        features: kept.filter((target) => target.properties!.outline).map((target) => ({
          type: 'Feature', properties: { colour: target.properties!.review === 'unreviewed' ? '#ffffff' : '#8ff0cf' }, geometry: target.properties!.outline,
        })),
      });
      this.source('chosen').setData({ type: 'FeatureCollection', features: targets.features.filter((target) => target.properties!.id === chosen) });
      if (this.boxes) this.drawBoxes();
    });
  }

  /** The rotated boxes, in place of the marks once they are large enough to be seen. */
  showBoxes(on: boolean) {
    if (on === this.boxes) return;
    this.boxes = on;
    this.when(() => {
      for (const id of ['targets', 'chosen']) this.map.setLayerZoomRange(id, 0, on ? BOXES_FROM : 24);
      this.drawBoxes();
    });
  }

  private drawBoxes() {
    const { all, chosen } = this.targetsNow;
    // Targets of another day would stand around nothing.
    const here = (target: GeoJSON.Feature) => !this.picture || this.picture.startsWith(`${target.properties!.image}/`);
    this.source('boxes').setData({
      type: 'FeatureCollection',
      features: !this.boxes ? [] : all.features.filter((target) => here(target) && (isKept(target) || target.properties!.id === chosen)).map((target) => {
        const { ring, sure } = boxOnMap(target);
        const colour = target.properties!.id === chosen ? '#ff9a4d' : target.properties!.review === 'unreviewed' ? '#ffffff' : '#8ff0cf';
        return { type: 'Feature', properties: { sure, colour }, geometry: { type: 'Polygon', coordinates: [ring] } };
      }),
    });
  }

  /** Puts this place in the middle, and keeps the zoom. */
  centre(at: [number, number]) {
    this.when(() => this.map.jumpTo({ center: at }));
  }

  /** The image from edge to edge, beside what covers the map at the top and at the right. */
  showImage(image: Image, top = 0, right = 0) {
    this.when(() => {
      const { clientWidth, clientHeight } = this.map.getContainer();
      const padding = { top: top + 40, right: right + 40, bottom: 60, left: 40 };
      const room = top > 0 && clientWidth - right > 400 && clientHeight - top > 300;
      this.map.fitBounds(bounds(image), { padding: room ? padding : 40, animate: false });
    });
  }

  /** All these images in sight. */
  showImages(images: Image[]) {
    this.when(() => {
      const all = images.map(bounds);
      const edge = (i: 0 | 1 | 2 | 3) => (i < 2 ? Math.min : Math.max)(...all.map((one) => one[i]));
      this.map.fitBounds([edge(0), edge(1), edge(2), edge(3)], { padding: 40, animate: false });
    });
  }

  /** Moves only if a part of the outline is out of sight. */
  revealOutline(image: Pick<FoundImage, 'footprint'>) {
    this.when(() => {
      const [west, south, east, north] = bounds(image);
      const seen = this.map.getBounds();
      if (!seen.contains([west, south]) || !seen.contains([east, north])) this.map.fitBounds([west, south, east, north], { padding: 40, animate: false });
    });
  }

  /** Shows the place of all these images. */
  showAll(images: Pick<FoundImage, 'footprint'>[]) {
    const ring = images.flatMap((image) => (image.footprint as unknown as Polygon).coordinates[0]!);
    this.when(() => this.map.fitBounds(around(ring), { padding: 60, animate: false }));
  }

  /** Moves only if the whole image is out of sight. */
  revealImage(image: Image) {
    this.when(() => {
      const [west, south, east, north] = bounds(image);
      const seen = this.map.getBounds();
      if (west > seen.getEast() || east < seen.getWest() || south > seen.getNorth() || north < seen.getSouth()) this.showImage(image);
    });
  }

  showTarget(at: [number, number]) {
    this.when(() => this.map.jumpTo({ center: at, zoom: Math.max(this.map.getZoom(), 13) }));
  }

  /** Moves only if the target is out of sight. */
  reveal(at: [number, number]) {
    this.when(() => { if (!this.map.getBounds().contains(at)) this.showTarget(at); });
  }

  zoom(by: number) {
    this.map.zoomTo(this.map.getZoom() + by);
  }
}

const STATE_COLOUR: Record<Image['state'], string> = {
  new: '#ffffff', queued: '#c4d2e0', running: '#56c7ff', paused: '#ffe07a', stopped: '#c9a7e8', failed: '#ff8b7b', needs_review: '#f4c59d', reviewed: '#8ff0cf',
};

const DEEPEST = { satellite: 14, streets: 19, seamarks: 18 };

const bounds = (image: Pick<FoundImage, 'footprint'>) => around((image.footprint as unknown as Polygon).coordinates[0]!);

const near = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y) < 9;
const closed = (ring: [number, number][]): Polygon => ({ type: 'Polygon', coordinates: [[...ring, ring[0]!]] });

function around(ring: [number, number][]): [number, number, number, number] {
  const [xs, ys] = [ring.map((p) => p[0]), ring.map((p) => p[1])];
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

function box(a: maplibregl.LngLat, b: maplibregl.LngLat): Polygon {
  const [west, east] = [Math.min(a.lng, b.lng), Math.max(a.lng, b.lng)];
  const [south, north] = [Math.min(a.lat, b.lat), Math.max(a.lat, b.lat)];
  return { type: 'Polygon', coordinates: [[[west, north], [east, north], [east, south], [west, south], [west, north]]] };
}

/** Marks that differ in shape, not only in colour (UI-7). */
function signs(): Record<string, ImageData> {
  const make = (size: number, colour: string, path: (c: CanvasRenderingContext2D, r: number) => void) => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size * 2;
    const c = canvas.getContext('2d')!;
    c.translate(size, size);
    for (const [width, stroke] of [[9, '#0c1b2e'], [4, colour]] as const) {
      c.lineWidth = width;
      c.strokeStyle = stroke;
      c.beginPath();
      path(c, size - 6);
      c.stroke();
    }
    return c.getImageData(0, 0, size * 2, size * 2);
  };
  const stripes = document.createElement('canvas');
  stripes.width = stripes.height = 24;
  const s = stripes.getContext('2d')!;
  s.strokeStyle = '#ffffff';
  s.lineWidth = 2;
  for (const x of [-24, 0, 24]) { s.moveTo(x, 24); s.lineTo(x + 24, 0); }
  s.stroke();
  return {
    stripes: s.getImageData(0, 0, 24, 24),
    waiting: make(24, '#ffffff', (c, r) => c.rect(-r, -r, 2 * r, 2 * r)),
    accepted: make(24, '#8ff0cf', (c, r) => c.arc(0, 0, r, 0, 7)),
    // An open arrow around the target, that points where it goes.
    ...Object.fromEntries(Object.entries({ waiting: '#ffffff', accepted: '#8ff0cf' }).map(([state, colour]) => [
      `${state}-goes`, make(34, colour, (c, r) => { c.moveTo(0, -r); c.lineTo(r * 0.6, -r * 0.3); c.lineTo(r * 0.6, r * 0.75); c.lineTo(-r * 0.6, r * 0.75); c.lineTo(-r * 0.6, -r * 0.3); c.closePath(); }),
    ])),
    manual: make(26, '#8ff0cf', (c, r) => { c.moveTo(0, -r); c.lineTo(r, 0); c.lineTo(0, r); c.lineTo(-r, 0); c.closePath(); }),
    removed: make(18, '#ffab9c', (c, r) => { c.moveTo(-r, -r); c.lineTo(r, r); c.moveTo(r, -r); c.lineTo(-r, r); }),
    fixed: make(18, '#ffe07a', (c, r) => { c.moveTo(0, -r); c.lineTo(r, r); c.lineTo(-r, r); c.closePath(); }),
    ...Object.fromEntries(Object.entries({ known: '#7fd6ff', missed: '#ffe07a', false: '#ff8b7b' }).flatMap(([kind, colour]) => [
      [`ais-${kind}-goes`, make(24, colour, (c, r) => { c.moveTo(0, -r); c.lineTo(r * 0.6, r); c.lineTo(0, r * 0.5); c.lineTo(-r * 0.6, r); c.closePath(); })],
      [`ais-${kind}-waits`, make(18, colour, (c, r) => { c.arc(0, 0, r * 0.75, 0, 7); c.moveTo(1, 0); c.arc(0, 0, 1, 0, 7); })],
    ])),
    chosen: make(36, '#ff9a4d', (c, r) => {
      for (const [x, y] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) {
        c.moveTo(x * r, y * r * 0.45); c.lineTo(x * r, y * r); c.lineTo(x * r * 0.45, y * r);
      }
    }),
  };
}

export const aisKey = (p: GeoJSON.GeoJsonProperties) => `${p!.image} ${p!.mmsi}`;

export function covers(image: Image, [x, y]: [number, number]): boolean {
  const ring = (image.footprint as unknown as Polygon).coordinates[0]!;
  let odd = false;
  for (let i = 1; i < ring.length; i++) {
    const [[x1, y1], [x2, y2]] = [ring[i - 1]!, ring[i]!];
    if (y1 > y !== y2 > y && x < x1 + ((y - y1) * (x2 - x1)) / (y2 - y1)) odd = !odd;
  }
  return odd;
}
