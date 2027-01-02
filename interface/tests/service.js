// A stand-in for the local service: the built page, made-up records, and a list of what was asked.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';

const PAGE = new URL('../../service/visint_service/interface/', import.meta.url).pathname.replace(/^\/([A-Z]:)/, '$1');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg' };
/** Made by the analysis itself, from the made-up sea of tests/test_insights.py. */
const INSIGHTS = JSON.parse(await readFile(new URL('insights.json', import.meta.url)));
const HEBREW_INSIGHTS = { ...INSIGHTS, ...JSON.parse(await readFile(new URL('insights-he.json', import.meta.url))) };
/** Plug-ins: one with all that the app can show, one for areas, and the ships with their own word. */
export const ALGORITHMS = {
  tanks: {
    name: 'tanks', title: 'Storage tanks and trucks', version: '2.1', satellites: ['S1', 'S2', 'L8', 'L9'], where: 'anywhere', shape: 'box',
    classes: [{ name: 'tank', title: 'Storage tank' }, { name: 'truck', title: 'Truck' }], features: ['motion', 'ais'], learns: true, compares: true, kinds: ['model', 'python'],
  },
  fields: {
    name: 'fields', title: 'Flooded fields', version: '1', satellites: ['S1', 'S2'], where: 'land', shape: 'area',
    classes: [{ name: 'field', title: 'Flooded field' }], features: [], learns: false, compares: false, kinds: ['command'],
  },
  ships: {
    name: 'ships', title: 'Ships', version: '1', satellites: ['S1', 'S2', 'L8', 'L9'], where: 'sea', shape: 'box',
    classes: [{ name: 'cargo', title: 'Cargo' }, { name: 'tug', title: 'Tug' }], features: ['motion', 'ais', 'wakes'], learns: true, compares: true, kinds: ['python'],
  },
};
/** What the service writes into the page. */
const NOUNS = { ships: { en: ['ship', 'ships'], he: ['ספינה', 'ספינות', 'ספינת'] } };
const PLAIN = { en: ['target', 'targets'], he: ['מטרה', 'מטרות', 'מטרת'] };
const STATES = ['running', 'queued', 'paused', 'failed', 'stopped', 'needs_review', 'reviewed', 'new'];

export const REGISTERED = { state: 'done', reference: 'Office map server', heights: 'DTM 10 m', moved_m: 41.6, bearing_deg: 52, before_m: 44, check_m: 7.2, places: 14, target_m: 20, note: null, pictures: 3, applied: true };

export function records(count = 24) {
  const images = Array.from({ length: count }, (_, i) => {
    const [west, north] = [50 + (i % 6) * 1.5, 26 - Math.floor(i / 6) * 1.5];
    return {
      id: `image${i}`, group_id: null, name: `S1A_IW_GRDH_1SDV_202412${10 + (i % 20)}T144651_20241223T144716_057121_${i}`,
      satellite: ['S1', 'S2', 'L8', 'L9'][i % 4], product_type: 'IW_GRDH', time_utc: `2024-12-${10 + (i % 20)}T14:46:51Z`,
      footprint: { type: 'Polygon', coordinates: [[[west, north], [west + 1.2, north], [west + 1.2, north - 1.2], [west, north - 1.2], [west, north]]] },
      state: STATES[i % 8], targets: i % 8 === 5 ? 3 : 0, to_review: i % 8 === 5 ? 3 : 0, removed: 1, in_library: i % 2 === 0, views: i % 8 === 5 ? ['true', 'nir'] : [], earlier_image_id: null,
      hidden: i % 4 === 1 ? { share: 0.23, outline: { type: 'MultiPolygon', coordinates: [[[[west, north], [west + 0.4, north], [west + 0.4, north - 0.3], [west, north]]]] } } : null,
      ais_targets: i % 8 === 5 ? 14 : 0, ais_missed: i % 8 === 5 ? 2 : 0,
      cutoff: i % 8 > 3 && i % 8 < 7 ? 0.7 : null,
      shapefile: i % 8 === 5 ? 'C:\\Users\\Operator\\AppData\\Local\\NavalyticsPlus\\output\\S1A_IW_GRDH_1SDV_20241223T144651.shp' : null,
    };
  });
  const jobs = images.filter((i) => i.state !== 'new').map((image, i) => ({
    id: `job-${image.id}`, image_id: image.id, earlier_image_id: null, position: i, stage: 'Finding targets', progress: 0.41, seconds_used: 60, seconds_left: 700,
    state: ['needs_review', 'reviewed'].includes(image.state) ? 'done' : image.state, targets_so_far: 12, detector: 'tanks 2.1', whole_image: true,
    error: image.state === 'failed' ? 'S1A_IW_GRDH_1SDV_20241213T144651: band VH is damaged or incomplete. Copy the product again.' : null,
    details: image.state === 'failed' ? 'RasterioIOError: vh.tiff, block 12' : null,
  }));
  const targets = images.filter((i) => i.targets).flatMap((image) => [0, 1, 2].map((n) => ({
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [image.footprint.coordinates[0][0][0] + 0.6, image.footprint.coordinates[0][0][1] - 0.6 - n * 0.25] },
    properties: { id: `${image.id}-${n}`, image: image.id, score: 0.9, confidence: 0.7, review: 'unreviewed', removed: n === 2 ? 'fixed_object' : '', motion: n === 1 ? 'moving' : 'standing', source: 'auto', length: 183, width: n === 1 ? null : 30, heading: 40, flags: 'near_shore', noted: false, ais: ['matched', 'no_match', ''][n], kind: ['tank', 'truck', ''][n], area: null, outline: null },
  })));
  const found = Array.from({ length: count }, (_, i) => ({
    id: i % 2 ? `S2C_MSIL2A_202612${10 + i}T065311_R020_T40RDN_20261223T101010` : `S1C_IW_GRDH_1SDV_202612${10 + i}T142350_20261223T142419_010903_015D${i}`,
    satellite: i % 2 ? 'S2' : 'S1', time_utc: `2026-12-${10 + (i % 20)}T14:23:50Z`, cloud: i % 2 ? 12.3 : null, covered: 0.87, in_library: i === 3, footprint: images[i].footprint,
  }));
  const orthophotos = count ? [{ id: 'f'.repeat(32), name: 'Harbour orthophoto 2023, north and south together', bounds: [50, 25, 51, 26] }] : [];
  const sources = [
    ...orthophotos.map((o) => ({ id: o.id, purpose: 'map', kind: 'file', name: o.name, place: '', layer: '', local: true, built_in: false, problem: null, credit: '' })),
    { id: 'm1', purpose: 'map', kind: 'wms', name: 'National orthophoto 25 cm', place: 'maps.example.com', layer: 'Orthophoto 2025', local: false, built_in: false, deepest: 20, problem: 'It needs the internet, which is switched off in Settings.', credit: '' },
    { id: 'm2', purpose: 'map', kind: 'wmts', name: 'Office map server', place: '10.20.0.15:8080', layer: 'Coast and harbours', local: true, built_in: false, problem: null, credit: '', deepest: 17 },
    { id: 'sentinel2', purpose: 'map', kind: 'online', name: 'Sentinel-2 map of the world', place: 'tiles.maps.eox.at', layer: '', local: false, built_in: true, problem: 'It needs the internet, which is switched off in Settings.', credit: 'Sentinel-2 cloudless by EOX' },
    { id: 'h1', purpose: 'heights', kind: 'folder', name: 'DTM 10 m', place: 'D:\\Maps\\DTM 10 m', layer: '', local: true, built_in: false, problem: null, credit: '' },
    { id: 'copernicus', purpose: 'heights', kind: 'online', name: 'Copernicus heights, 90 m', place: 'copernicus-dem-90m.s3.amazonaws.com', layer: '', local: false, built_in: true, problem: 'It needs the internet, which is switched off in Settings.', credit: '' },
  ];
  const ais = targets.filter((s) => !s.properties.id.endsWith('0')).map((s, i) => ({
    type: 'Feature', geometry: { type: 'Point', coordinates: [s.geometry.coordinates[0] + 0.1, s.geometry.coordinates[1]] },
    properties: { image: s.properties.image, mmsi: `47000000${i}`, speed: 11.2, course: 215, length: 183, state: 'missed', why: null },
  }));
  const aisLayers = count ? [{ id: 'a'.repeat(32), name: 'AIS of the Gulf of Oman and the Strait of Hormuz, December 2024', targets: 5123, positions: 1234567, first_utc: '2024-12-10T00:00:00Z', last_utc: '2024-12-31T23:59:59Z' }] : [];
  const detectors = [
    { satellite: 'S1', targets: 412, others: 95, images: 18, missing: null, versions: [] },
    { satellite: 'S2', targets: 640, others: 210, images: 12, missing: null, versions: [
      ...Array.from({ length: 9 }, (_, i) => ({ id: `${i + 1}`.repeat(32), number: i + 1, made_utc: `2026-12-${17 + i}T10:00:00Z`, targets: 480, others: 160, lost_images: 0, cutoff: 0.6, checked: 170, before: { found: 160, false: 44 }, after: { found: 161, false: 19 }, in_use: i === 1 })),
    ] },
    { satellite: 'L8', targets: 12, others: 3, images: 2, missing: 'Needs 100 reviewed targets in 4 images or more. There are 12 in 2.', versions: [] },
  ];
  return { algorithm: ALGORITHMS.tanks, training: null, detectors, ais, aisLayers, groups: [], images, jobs, targets, orthophotos, sources: count ? sources : sources.filter((s) => s.built_in), found, online: false, downloads: [], chat: 'ready' };
}

/** The same library in two jobs, with some images in none. */
export function grouped(data) {
  data.groups = [{ id: 'g1', name: 'Fujairah anchorage and the lanes to the Strait of Hormuz' }, { id: 'g2', name: 'Week 51' }];
  data.images.forEach((image, i) => { image.group_id = [null, 'g1', 'g2'][Math.floor(i / 8)]; });
  return data;
}

/** Two folders of images: satellite images of all kinds, and files that are only listed. */
export function catalogued(data) {
  data.folders = [
    { id: 'c0', path: 'D:\\Satellite images\\Archive', home: true, images: 1240, others: 31, unusable: 4, looking: false, done: 0, total: 0, looked_utc: '2027-01-02T06:00:00Z', problem: null },
    { id: 'c1', path: '\\\\station\\images\\received from the ground station in the north', home: false, images: 86, others: 0, unusable: 0, looking: false, done: 0, total: 0, looked_utc: null, problem: 'The folder cannot be reached. Check the drive, or choose another one.' },
  ];
  data.entries = data.images.map((image, i) => ({
    id: `c${i}`, path: `D:\\Satellite images\\Archive\\${image.name}.SAFE`, name: image.name, kind: 'product', satellite: image.satellite, time_utc: image.time_utc, cloud: image.satellite === 'S1' ? null : 12.4,
    footprint: image.footprint, covered: null, megabytes: 812.4, problem: null, in_library: i === 1,
  }));
  return data;
}

/** Jobs that work by themselves: one that watches an archive with results nobody saw, and two others. */
export function working(data) {
  const area = { type: 'Polygon', coordinates: [[[50.2, 24.8], [51.6, 24.8], [51.6, 25.9], [50.2, 25.9], [50.2, 24.8]]] };
  const plan = {
    mode: 'hybrid', source: 'online', folder: null, existing: false, area, inside_only: true, radar: true, optical: true, most_cloud: 40, least_cover: 50,
    start: '2026-12-01T00:00:00Z', until: null, minutes: 360, georegister: true, georegister_options: null, notify: 'alert', copy_to_library: false,
  };
  const counts = { waiting: 0, done: 0, failed: 0, skipped: 0, targets: 0, unseen: 0, unseen_targets: 0 };
  const one = { looking: false, looked_utc: '2027-01-02T06:00:00Z', next_utc: '2027-01-02T12:00:00Z', problem: null, state: 'active' };
  const names = ['Fujairah anchorage, daily', 'Images from the ground station', 'Strait of Hormuz, December'];
  data.groups = names.map((name, i) => ({ id: `m${i}`, name }));
  data.images.slice(5, 7).forEach((image) => { image.group_id = 'm0'; });
  data.workflows = [
    { ...one, id: 'm0', name: names[0], plan, counts: { waiting: 3, done: 12, failed: 1, skipped: 2, targets: 184, unseen: 2, unseen_targets: 31 } },
    { ...one, id: 'm1', name: names[1], plan: { ...plan, mode: 'folder', source: 'folder', folder: '\\\\station\\images\\incoming', area: null, minutes: 5, georegister: false }, problem: 'The folder cannot be reached. Check the drive, or choose another one.', counts },
    { ...one, id: 'm2', name: names[2], plan: { ...plan, mode: 'history', until: '2026-12-31T00:00:00Z', notify: 'screen' }, state: 'ended', next_utc: null, counts: { ...counts, done: 46, targets: 912 } },
  ];
  const item = (i, state, more = {}) => ({
    key: `S1C_IW_GRDH_1SDV_2026122${i}T142350`, name: `S1C_IW_GRDH_1SDV_2026122${i}T142350`, state, image_id: null, satellite: i % 2 ? 'S2' : 'S1', time_utc: `2026-12-3${i % 2}T0${i}:43:01Z`,
    cloud: i % 2 ? 12 : null, covered: 0.87, targets: 0, note: null, seen: false, changed_utc: '2027-01-02T06:00:00Z', ...more,
  });
  data.items = [
    item(1, 'fetching'), item(2, 'registering', { image_id: 'image7' }), item(3, 'searching', { image_id: 'image0' }),
    item(4, 'done', { image_id: 'image5', targets: 17, note: 'Moved 14 m, check 6 m.' }), item(5, 'done', { image_id: 'image6', targets: 14 }),
    item(6, 'failed', { note: 'The Level-1C product of this image is not available yet. Try later.' }), item(7, 'skipped', { covered: 0.12, note: 'It shows too little of the area.' }),
    item(8, 'arriving', { satellite: null, time_utc: null, covered: null }),
  ];
  data.downloads = [{ id: data.items[0].key, name: data.items[0].key, state: 'running', progress: 0.62, megabytes: 812, error: null }];
  return data;
}

export async function serve(data = records()) {
  const asked = [];
  const queries = [];
  const open = new Set();
  let library = 1;
  let catalog = 1;
  const now = () => JSON.stringify({ jobs: data.jobs, library, catalog, making_pictures: 3, registering: data.images.some((i) => i.registration?.state === 'running') ? 'Comparing with the map' : null, downloads: data.downloads, training: data.training, locked_shapefiles: [data.images[5]?.name].filter(Boolean) });
  const change = () => { library += 1; catalog += 1; for (const page of open) page.write(`data: ${now()}\n\n`); };

  const server = createServer(async (request, answer) => {
    const path = decodeURIComponent(new URL(request.url, 'http://x').pathname);
    const json = (content) => { answer.setHeader('content-type', 'application/json'); answer.end(JSON.stringify(content)); };
    if (!path.startsWith('/api/')) {
      try {
        const file = await readFile(join(PAGE, path === '/' ? 'index.html' : path));
        answer.setHeader('content-type', TYPES[extname(path === '/' ? '.html' : path) || '.html'] ?? 'application/octet-stream');
        if (path === '/') {
          const { name, features } = data.algorithm;
          const about = JSON.stringify({ name, noun: NOUNS[name] ?? PLAIN, wakes: features.includes('wakes') }).replaceAll('"', '&quot;');
          return answer.end(file.toString().replace('<html lang="en">', `<html ${data.language === 'he' ? 'lang="he" dir="rtl"' : 'lang="en"'} ${data.me ? 'data-shared ' : ''}data-algorithm="${about}">`));
        }
        return answer.end(file);
      } catch { answer.statusCode = 404; return answer.end(); }
    }
    if (path === '/api/take/ticket') { answer.setHeader('content-disposition', 'attachment; filename="log.zip"'); return answer.end('zip'); }
    if (request.headers['x-visint-session'] !== 'test') { answer.statusCode = 403; return json({ message: 'Open the app from its own icon to sign in.' }); }
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = Buffer.concat(chunks).toString();
    if (request.method !== 'GET') asked.push(`${request.method} ${path.slice(5)}${body && body.length < 900 ? ` ${body}` : ''}`);
    if (request.method === 'DELETE' && request.url.includes('?')) queries.push(request.url.slice(5));
    const call = `${request.method} ${path}`;
    if (call === 'PUT /api/language') { data.language = JSON.parse(body).language; return json({ language: data.language }); }
    if (call === 'GET /api/events') {
      answer.setHeader('content-type', 'text/event-stream');
      answer.write(`data: ${now()}\n\n`);
      open.add(answer);
      return request.on('close', () => open.delete(answer));
    }
    if (call === 'GET /api/insights') {
      const image_ids = data.images.filter((i) => ['needs_review', 'reviewed'].includes(i.state)).map((i) => i.id);
      const waiting = (ids) => Object.fromEntries(data.images.filter((i) => i.to_review && ids.includes(i.id)).map((i) => [i.id, i.to_review]));
      if (data.groups.length) {
        const part = (within, group_id, ids) => ({ within, group_id, image_ids: ids, to_review: waiting(ids), radar: 0, optical: ids.length });
        const of = (id) => image_ids.filter((one) => data.images.find((i) => i.id === one).group_id === id);
        return json([...data.groups.map((g) => part('group', g.id, of(g.id))), part('none', null, of(null)), part('all', null, image_ids)].filter((a) => a.image_ids.length));
      }
      return json(image_ids.length ? [{ within: 'all', group_id: null, image_ids, to_review: waiting(image_ids) }] : []);
    }
    if (call === 'POST /api/insights') return json(data.language === 'he' ? HEBREW_INSIGHTS : INSIGHTS);
    if (call === 'POST /api/insights/report') return json({ folder: 'C:\\Users\\Operator\\AppData\\Local\\NavalyticsPlus\\insights\\Area report 2026-12-25 120000', files: ['report.html'] });
    if (path.includes('/levels/')) return json({ stretch: '10-90,20-95,30-99@80' });
    if (call === 'GET /api/images') return json(data.images);
    if (call === 'GET /api/groups') return json(data.groups);
    if (call === 'PUT /api/online') {
      data.online = JSON.parse(body).on;
      for (const s of data.sources) s.problem = s.local || data.online ? null : 'It needs the internet, which is switched off in Settings.';
      change();
    }
    if (call === 'GET /api/sources') return json(data.sources);
    if (call === 'POST /api/sources/look') {
      const { purpose, address } = JSON.parse(body);
      if (address.includes('nothing')) { answer.statusCode = 409; return json({ message: 'The map service does not answer. Try again later.' }); }
      return json({ kind: purpose === 'map' ? 'wms' : 'wcs', title: 'Map server of the harbour', local: address.includes('//10.'), layers: [{ name: 'ortho', title: 'Orthophoto 2026' }, { name: 'chart', title: 'Coastline' }] });
    }
    if (call === 'POST /api/sources') {
      const { purpose, name, layer } = JSON.parse(body);
      data.sources.splice(2, 0, { id: 'new', purpose, kind: 'wms', name, place: '10.20.0.16', layer, local: true, built_in: false, problem: null, credit: '', deepest: purpose === 'map' ? 20 : null });
      change();
      return json(data.sources[2]);
    }
    if (call.startsWith('POST /api/sources/') && path.endsWith('/check')) return json({ seconds: 0.4, picture: data.picture ?? null, about: 'It answers.' });
    if (call.startsWith('DELETE /api/sources/')) { data.sources = data.sources.filter((s) => !path.endsWith(s.id)); change(); }
    if (call === 'POST /api/registrations') {
      for (const id of JSON.parse(body).image_ids) data.images.find((i) => i.id === id).registration = { ...REGISTERED, state: 'running', moved_m: null, check_m: null, pictures: 0, applied: false };
      change();
    }
    if (call.startsWith('DELETE /api/registrations/')) { data.images.find((i) => path.endsWith(`/${i.id}`)).registration = null; change(); }
    if (call.startsWith('GET /api/registrations/')) { answer.setHeader('content-type', 'image/webp'); return answer.end(data.pictures?.(path) ?? ''); }
    if (call === 'GET /api/workflows') return json(data.workflows ?? []);
    if (path.endsWith('/items')) return json(data.items ?? []);
    if (call === 'POST /api/workflows/preview') return json({ images: 46, first_utc: '2026-12-01T02:10:00Z', last_utc: '2026-12-31T02:10:00Z' });
    if (path.startsWith('/api/workflows')) {
      const sent = body ? JSON.parse(body) : null;
      const id = path.split('/')[3];
      const old = (data.workflows ??= []).find((w) => w.id === id);
      if (call === 'POST /api/workflows') {
        const group = sent.group.id ? data.groups.find((g) => g.id === sent.group.id) : { id: 'new', name: sent.group.name };
        if (!sent.group.id) data.groups.unshift(group);
        data.workflows.unshift({ ...group, plan: sent.plan, state: 'active', looking: false, looked_utc: null, next_utc: '2027-01-02T12:00:00Z', problem: null, counts: { waiting: 0, done: 0, failed: 0, skipped: 0, targets: 0, unseen: 0, unseen_targets: 0 } });
        change();
        return json(data.workflows[0]);
      }
      if (request.method === 'PUT') { old.plan = sent; change(); return json(old); }
      if (path.endsWith('/seen')) Object.assign(old.counts, { unseen: 0, unseen_targets: 0 });
      if (path.endsWith('/pause')) Object.assign(old, { state: 'paused', next_utc: null });
      if (path.endsWith('/resume')) Object.assign(old, { state: 'active', next_utc: '2027-01-02T12:00:00Z' });
      if (request.method === 'DELETE') data.workflows = data.workflows.filter((w) => w !== old);
      change();
    }
    if (call === 'GET /api/catalog/folders') return json(data.folders ?? []);
    if (call === 'POST /api/catalog/search') {
      const wanted = JSON.parse(body);
      const others = ['flight over the harbour.mp4', 'orthophoto of the north pier.tif'].map((name, i) => ({ id: `o${i}`, path: `D:\\images\\${name}`, name, kind: i ? 'picture' : 'movie', satellite: null, time_utc: null, cloud: null, footprint: null, covered: null, megabytes: 1420, in_library: false, problem: wanted.show === 'unusable' ? 'image.zip is damaged and cannot be read.' : null }));
      const entries = wanted.show === 'images' ? (data.entries ?? []).filter((e) => e.name.includes(wanted.words) && (!wanted.satellites.length || wanted.satellites.includes(e.satellite))).map((e) => ({ ...e, covered: wanted.area ? 0.87 : null })) : others;
      return json({ total: entries.length > 20 ? 1326 : entries.length, entries });
    }
    if (call === 'POST /api/catalog/import') return json(JSON.parse(body).ids.map((id) => ({ path: id, image: data.images[7], already_added: false, problem: null })));
    if (path.startsWith('/api/catalog/folders')) {
      const id = path.split('/')[4];
      if (call === 'POST /api/catalog/folders') (data.folders ??= []).push({ id: 'new', images: 0, others: 0, unusable: 0, looking: true, done: 0, total: 0, looked_utc: null, problem: null, ...JSON.parse(body) });
      if (path.endsWith('/home')) for (const f of data.folders) f.home = f.id === id;
      if (request.method === 'DELETE') data.folders = data.folders.filter((f) => f.id !== id);
      change();
    }
    if (call === 'POST /api/search') return json(data.found);
    if (call.endsWith('/size')) return json(812.4);
    if (call.endsWith('/earlier')) return json({ ...data.found[0], id: 'S1C_IW_GRDH_1SDV_20261012T142350_x' });
    if (call === 'POST /api/downloads') { for (const id of JSON.parse(body).ids) data.downloads.push({ id, name: id, state: ['running', 'failed', 'queued'][data.downloads.length % 3], progress: 0.4, megabytes: 1167.1, error: 'The download broke off. Try again; it goes on where it stopped.' }); change(); }
    if (call === 'POST /api/chat') {
      const said = data.says?.(JSON.parse(body)) ?? { text: 'There are 9 targets.\n- 3 in the first image\n- 6 in the others\nNone of them is reviewed yet.', basis: 'data', lookups: [{ name: 'count_targets', choices: { motion: 'moving', group_by: 'image' }, found: 9 }], targets: data.targets.slice(0, 3).map((s) => ({ id: s.properties.id, image_id: s.properties.image })), tables: [{ title: 'Moving targets by image', columns: ['Image', 'Targets', 'Median length, m', 'Median speed, kn'], rows: [[data.images[0]?.name ?? 'S1A', 3, 182, 11.5], ['Another image', 6, 95.5, null]], chart: [1], note: '' }] };
      answer.write(`${JSON.stringify({ step: 'thinking' })}\n`);
      return setTimeout(() => answer.end(`${JSON.stringify(said.problem ? { step: 'failed', problem: said.problem } : { step: 'done', answer: said })}\n`), data.wait ?? 150);
    }
    if (call === 'POST /api/area') return json({ area: { type: 'Polygon', coordinates: [[[50, 24], [52, 24], [52, 25], [50, 24]]] }, parts: 2, exact: false });
    if (call === 'GET /api/ais') return json(data.aisLayers);
    if (call === 'GET /api/ais/targets') return json({ type: 'FeatureCollection', features: data.ais });
    if (call === 'POST /api/ais/look') {
      const columns = JSON.parse(body).columns ?? { mmsi: 'MMSI', time: 'Position time', lat: 'Latitude', lon: null, speed: 'SOG', course: 'COG', length: null };
      return json({ names: ['MMSI', 'Position time', 'Latitude', 'East', 'SOG', 'COG'], has_places: false, columns, zone_known: false, order_unsure: true, first: columns.lon ? { Target: '470000001', Place: '25.5000, 56.5000', Time: '03 Apr 2026, 07:00', Speed: '12.3 knots' } : {} });
    }
    if (call === 'POST /api/ais') return json(data.aisLayers[0]);
    if (call.startsWith('GET /api/targets/') && path.endsWith('/ais')) return json([{ mmsi: '470000001', distance_m: 812, length_m: 183, speed_kn: 11 }]);
    if (call.startsWith('PUT /api/targets/motion')) {
      const wanted = JSON.parse(body);
      const before = (wanted.ids ?? wanted.map((b) => b.id)).map((id, i) => {
        const p = data.targets.find((s) => s.properties.id === id).properties;
        const old = { id, motion: p.motion, motion_by: 'model', speed_kn: 12, review: p.review };
        Object.assign(p, wanted.ids ? { motion: wanted.motion, review: 'edited' } : { motion: wanted[i].motion, review: wanted[i].review });
        return old;
      });
      change();
      return json(before);
    }
    if (call.startsWith('PUT /api/targets/')) return json({});
    if (call === 'GET /api/orthophotos') return json(data.orthophotos);
    if (call === 'GET /api/targets') return json({ type: 'FeatureCollection', features: data.targets });
    if (call === 'GET /api/fixed-objects') return json({ type: 'FeatureCollection', features: [] });
    if (call.endsWith('/fixed')) data.targets.find((s) => path.includes(`/${s.properties.id}/`)).properties.removed = JSON.parse(body).fixed ? 'fixed_object' : '';
    if (path.endsWith('/crop')) { answer.setHeader('content-type', 'image/svg+xml'); return answer.end('<svg xmlns="http://www.w3.org/2000/svg"/>'); }
    if (call === 'PATCH /api/targets') { for (const id of JSON.parse(body).ids) data.targets.find((s) => s.properties.id === id).properties.review = JSON.parse(body).review; change(); }
    if (call === 'POST /api/targets') return json({ ...data.targets[0].properties, id: 'image5-0' });
    if (call.startsWith('GET /api/targets/') || call.startsWith('PATCH /api/targets/') || call.endsWith('/fixed')) {
      const target = data.targets.find((s) => path.replace('/fixed', '').endsWith(s.properties.id));
      if (body && !path.endsWith('/fixed')) Object.assign(target.properties, JSON.parse(body), JSON.parse(body).motion && { review: 'edited' });
      if (body) change();
      const p = target.properties;
      return json({
        id: p.id, image_id: p.image, lon: 50.1234, lat: 25.4321, source: 'auto', score: 0.93, confidence: 0.75, length_m: 183, width_m: null, heading_deg: null, speed_kn: null,
        area_m2: p.area, target_type: p.target_type ?? p.kind, motion: p.motion, motion_by: 'no_search', review: p.review, ais_status: 'matched', mmsi: '470000009', ais_distance_m: 35, ais_by_operator: false, flags: ['near_shore', 'no_earlier_image', 'incomplete'], filter_reason: p.removed || null, zone: 'Eastern Mediterranean', note: 'A tank beside another one',
      });
    }
    if (call === 'GET /api/status') return json({ me: data.me ?? null, version: '0.1.0', catalog_folder: data.folders?.find((f) => f.home)?.path ?? null, air_gapped: !data.online, can_go_online: true, free_disk_gb: 212.4, processor: 'all', graphics_card: 'Not using an NVIDIA graphics card: none was found, or its driver is too old.', language: data.language ?? 'en', extra_shapefiles: false, self_test: 'passed', algorithm: data.algorithm, georegistration: data.georegistration ?? null, folder: 'C:\\Users\\Operator\\AppData\\Local\\NavalyticsPlus', packages: { coastline: true, background: true, models: ['S1', 'S2', 'L8', 'L9'] }, chat: data.chat });
    if (call === 'GET /api/background') return json(data.background ?? { type: 'FeatureCollection', features: [] });
    if (call === 'GET /api/algorithms') return json({ now: data.algorithm, ready: true, installed: Object.values(ALGORITHMS), problems: ['The plug-in roofs has no plugin.json that can be read.'] });
    if (call === 'PUT /api/algorithms') { data.algorithm = Object.values(ALGORITHMS).find((a) => a.name === JSON.parse(body).name); change(); }
    if (call === 'GET /api/detectors') return json({ detectors: data.detectors, problem: null });
    if (call === 'POST /api/detectors/training') { data.training = { satellite: JSON.parse(body).satellite, stage: 'Training', progress: 0.37 }; change(); }
    if (call === 'DELETE /api/detectors/training') { data.training = null; change(); }
    if (call === 'PUT /api/detectors/in-use') { const { satellite, id } = JSON.parse(body); for (const v of data.detectors.find((d) => d.satellite === satellite).versions) v.in_use = v.id === id; change(); }
    if (call === 'GET /api/wakes') return json({ type: 'FeatureCollection', features: data.wakes ?? [] });
    if (call === 'POST /api/training') return json({ folder: 'C:\\out\\target training data', targets: 2, left_out: 1 });
    if (call === 'GET /api/people') return json(data.people);
    if (call === 'POST /api/people') {
      const { name, role } = JSON.parse(body);
      data.people.push({ id: name, name, role, created_utc: '2027-01-02T10:00:00Z', seen_utc: null });
      return json({ name, address: 'https://ships.example:8443/#key=made-up' });
    }
    if (call === 'GET /api/server-files') {
      const at = new URL(request.url, 'http://x').searchParams.get('path');
      if (!at) return json({ path: null, parent: null, more: 0, entries: ['/data/images', '/data/maps'].map((one) => ({ name: one, path: one, folder: true, bytes: null })) });
      return json({ path: at, parent: null, more: 0, entries: [{ name: 'week 51', path: `${at}/week 51`, folder: true, bytes: null }, ...Array.from({ length: 30 }, (_, i) => ({ name: `${data.images[i % 24].name}-${i}.zip`, path: `${at}/${i}.zip`, folder: false, bytes: 8e8 })), { name: 'notes.docx', path: `${at}/notes.docx`, folder: false, bytes: 10 }] });
    }
    if (call === 'POST /api/save-as') return json('/data/exchange/x/log.zip');
    if (call === 'POST /api/fetch') return json('/api/take/ticket');
    if (call.startsWith('PUT /api/uploads/')) return json('/data/exchange/x/area.geojson');
    if (call === 'POST /api/choose') return json(['C:\\images\\good.zip', 'C:\\images\\bad.zip']);
    if (call === 'POST /api/images') return json([{ path: 'good.zip', image: data.images[7], already_added: false, problem: null }, { path: 'C:\\images\\bad.zip', image: null, already_added: false, problem: 'bad.zip is damaged and cannot be read.' }]);
    if (call === 'POST /api/drops') return json('0'.repeat(32));
    if (call.startsWith('POST /api/drops/')) return json([{ path: 'dropped', image: data.images[7], already_added: false, problem: null }]);
    if (call === 'POST /api/jobs') return json([]);
    answer.statusCode = 204;
    answer.end();
  });
  await new Promise((ready) => server.listen(0, '127.0.0.1', ready));
  return {
    address: `http://127.0.0.1:${server.address().port}/#key=test`, asked, queries, data, change,
    close: () => { for (const page of open) page.end(); server.closeAllConnections(); return new Promise((done) => server.close(done)); },
  };
}
