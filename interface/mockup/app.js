'use strict';
// A mock-up for trying the four screens. Nothing here detects ships or saves files.
// Real: the images and the ship positions. Made up: scores, sizes, AIS, job times, other images.

const $ = (selector) => document.querySelector(selector);
const esc = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const NEAR_STILL = new Set([1, 2, 3, 5, 6, 15, 16, 18, 19, 24, 27, 30, 43, 55, 66]);
const AIS = ['matched', 'no match', 'no match', 'ambiguous'];

const ships = POSITIONS.map(([x, y, lon, lat], i) => ({
  id: i + 1, pic: i, x, y, lon, lat,
  score: 99 - ((i * 37) % 19),
  length: 12 + ((i * 7) % 24),
  heading: (i * 47) % 360,
  moving: !NEAR_STILL.has(i),
  ais: AIS[(i * 5) % 4],
  review: i % 9 === 4 ? 'declined' : i % 5 === 0 ? 'accepted' : 'to review',
  hand: false,
}));

const square = (x, y) => [[x, y], [x + 10980, y], [x + 10980, y + 10980], [x, y + 10980]];
const strip = [[-9996 + 3000, 10002], [984, 10002], [984, 20982], [-9996 + 600, 20982]];
const images = [
  { id: 1, sat: 'Sentinel-2', time: '2024-12-21 07:02', state: 'needs review', shape: square(0, 0), pic: 'scene-1.jpg', at: [0, 0] },
  { id: 2, sat: 'Sentinel-2', time: '2023-04-01 06:56', state: 'running', done: 41, shape: strip, pic: 'scene-2.jpg', at: [-9996, 10002] },
  { id: 3, sat: 'Sentinel-2', time: '2020-05-16 06:56', state: 'new', shape: strip, pic: 'scene-3.jpg', at: [-9996, 10002] },
  { id: 4, sat: 'Sentinel-1', time: '2024-12-20 14:51', state: 'queued', shape: [[-4000, -3500], [21000, 900], [17800, 17600], [-7300, 13200]] },
  { id: 5, sat: 'Landsat 9', time: '2024-12-18 07:08', state: 'failed', shape: [[3000, -6000], [20500, -3100], [16900, 14800], [-700, 11900]] },
  { id: 6, sat: 'Landsat 8', time: '2024-12-10 07:08', state: 'new', shape: [[4000, -5600], [21500, -2700], [17900, 15200], [300, 12300]] },
  { id: 7, sat: 'Sentinel-1', time: '2024-12-08 14:51', state: 'new', shape: [[-4300, -3300], [20700, 1100], [17500, 17800], [-7600, 13400]] },
  { id: 8, sat: 'Sentinel-2', time: '2024-12-06 07:02', state: 'new', shape: square(0, 0) },
];
const imageBy = (id) => images.find((image) => image.id === id);

const ui = {
  screen: 'home', online: true, ship: 40, image: 1, ticked: new Set([3, 6]), picked: new Set(),
  page: {}, tab: 'General', tool: 'move', area: null, ruler: null, useArea: false, layersOpen: false,
  layers: { Images: true, Footprints: true, Ships: true, Wakes: true, AIS: false },
  contrast: 100, band: 'True colour', sort: 'Lowest score', review: 'to review', motion: 'Any motion', ais: 'Any AIS', size: 'Any length',
  theme: 'Match Windows', copy: false,
};
const undo = [];
const view = { x: 9990, y: 2900, zoom: 0 };

const STATE_SIGN = { new: '○', queued: '…', running: '▶', paused: '❚❚', 'needs review': '◆', reviewed: '✓', failed: '!', stopped: '■' };
const count = (state) => ships.filter((ship) => ship.review === state).length;
const button = (act, text, { id = '', off = false, kind = '', on, name } = {}) =>
  `<button ${name ? `aria-label="${name}" title="${name}"` : ''} data-act="${act}" data-id="${esc(id)}" class="${kind}" ${off ? 'disabled' : ''} ${on === undefined ? '' : `aria-pressed="${on}"`}>${text}</button>`;
const choose = (key, options, name) =>
  `<select id="${key}" data-key="${key}" aria-label="${name}">${options.map((o) => `<option ${o === ui[key] ? 'selected' : ''}>${o}</option>`).join('')}</select>`;

/* Lists: show what fits, and turn pages for the rest. */
function pages(name, host, items, draw, tileWidth, tileHeight) {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const gap = parseFloat(getComputedStyle(host).rowGap) || 0;
  const columns = Math.max(1, Math.floor((host.clientWidth + gap) / (tileWidth * rem + gap)));
  const rows = Math.max(1, Math.floor((host.clientHeight + gap) / (tileHeight * rem + gap)));
  const total = Math.max(1, Math.ceil(items.length / (columns * rows)));
  const page = ui.page[name] = Math.min(Math.max(ui.page[name] || 0, 0), total - 1);
  host.style.gridTemplateColumns = `repeat(${columns}, minmax(0, 1fr))`;
  host.style.gridAutoRows = `${(host.clientHeight + gap) / rows - gap}px`;
  if (name !== 'gallery') host.style.gridAutoRows = `minmax(0, ${tileHeight}rem)`;
  host.innerHTML = items.slice(page * columns * rows, (page + 1) * columns * rows).map(draw).join('');
  host.nextElementSibling.innerHTML = button('turn', '‹ Back', { id: `${name}:-1`, off: page === 0 })
    + `<span>Page ${page + 1} of ${total}</span>` + button('turn', 'Next ›', { id: `${name}:1`, off: page === total - 1 })
    + (host.nextElementSibling.dataset.more || '');
  return { columns, per: columns * rows };
}

function jobButtons(image) {
  const s = image.state;
  const go = s === 'paused' ? 'Resume' : 'Start';
  return button('job', go, { id: `${image.id}:${go}`, off: !['paused', 'new', 'stopped', 'failed'].includes(s) })
    + button('job', 'Pause', { id: `${image.id}:Pause`, off: s !== 'running' })
    + button('job', 'Stop', { id: `${image.id}:Stop`, off: !['running', 'paused', 'queued'].includes(s) })
    + button('job', 'Delete', { id: `${image.id}:Delete`, kind: 'bad', off: s === 'new' });
}
const stateText = (image) => `${STATE_SIGN[image.state]} ${image.state}${['running', 'paused'].includes(image.state) ? ` ${Math.floor(image.done)}%` : ''}`;
const progress = (image) => ['running', 'paused'].includes(image.state) ? `<div class="bar"><i style="width:${image.done}%"></i></div>` : '';

const screens = {
  home() {
    const left = count('to review');
    $('#screen').innerHTML = `<div class="home">
      <header><h1>Find ships in satellite images</h1><p>Add an image. The app recognises the satellite and does the rest.</p>
        <div class="start">
          ${button('add', 'Add images<span>Choose files or drop them in the window</span>')}
          ${ui.online ? button('search', 'Search for images<span>Draw an area and pick dates</span>') : ''}
          ${button('review', left ? `Review ${left} ships<span>From the image of 21 December 2024</span>` : 'All ships reviewed<span>Open the gallery</span>')}
        </div></header>
      <section class="work"><h2>Recent work</h2><div class="list" id="jobs"></div><div class="pages"></div></section></div>`;
    pages('jobs', $('#jobs'), images.filter((i) => i.state !== 'new'), (image) => `<div class="item"><span aria-hidden="true">${STATE_SIGN[image.state]}</span>
      <button class="name" data-act="show" data-id="${image.id}"><div class="cut">${image.sat}, ${image.time} UTC</div>
      <span class="soft cut">${note(image)}</span>${progress(image)}</button><div class="row wide">${jobButtons(image)}</div></div>`, 44, 3.7);
  },

  map() {
    const image = imageBy(ui.image);
    const chosen = ui.ticked.size;
    $('#screen').innerHTML = `<div class="map">
      <section class="side"><div class="row"><h2>Images</h2><span class="push"></span>${ui.online ? button('search', 'Search') : ''}${button('add', 'Add')}</div>
        <div class="list" id="images"></div><div class="pages"></div>
        <div><label><input type="checkbox" id="useArea" data-flag="useArea" ${ui.useArea ? 'checked' : ''} ${ui.area ? '' : 'disabled'}>Only inside the drawn area</label>
        <div class="row" style="margin-top:.4rem">${button('start', chosen ? `Find ships in ${chosen} image${chosen > 1 ? 's' : ''}` : 'Tick images to start', { kind: 'main', off: !chosen })}</div></div></section>
      <section class="stage"><canvas id="canvas" tabindex="0" aria-label="Map. Arrow keys move, plus and minus zoom."></canvas>
        <div class="tools">${[['move', 'Move'], ['area', 'Draw area'], ['ship', 'Add missed ship'], ['ruler', 'Measure']].map(([id, text]) => button('tool', text, { id, on: ui.tool === id })).join('')}
          ${button('layers', 'Layers', { on: ui.layersOpen })}${button('zoom', '+', { id: 1.6, name: 'Zoom in' })}${button('zoom', '−', { id: .625, name: 'Zoom out' })}</div>
        <div class="foot"><span id="where"></span><span><span id="far"></span><span class="scale" id="scale" style="display:block"></span></span><span class="wide cut">Copernicus Sentinel data 2020–2024. Sample scores, sizes and AIS.</span></div>
        <div id="card"></div></section></div>`;
    pages('images', $('#images'), images, (i) => `<div class="item" aria-selected="${i === image}">
      <input type="checkbox" data-tick="${i.id}" aria-label="Choose ${i.sat} ${i.time}" ${ui.ticked.has(i.id) ? 'checked' : ''} ${['new', 'failed', 'stopped'].includes(i.state) ? '' : 'disabled'}>
      <button class="name" data-act="show" data-id="${i.id}"><div class="cut">${i.sat}</div><span class="soft cut">${i.time}</span>${progress(i)}</button>
      <span class="state">${stateText(i)}</span></div>`, 16, 3.6);
    $('.stage').style.setProperty('--tools', `${$('.tools').offsetHeight}px`);
    card();
    fitMap();
  },

  gallery() {
    $('#screen').innerHTML = `<div class="gallery">
      <div class="row"><h2>Ships</h2><span class="soft cut">${count('to review')} to review, ${count('accepted')} accepted, ${count('declined')} declined</span><span class="push"></span>
        ${button('undo', 'Undo', { off: !undo.length })}${button('export', 'Save shapefile', { kind: 'main' })}</div>
      <div class="filters">${choose('review', ['All', 'to review', 'accepted', 'declined'], 'Review state')}${choose('motion', ['Any motion', 'Moving', 'Standing'], 'Motion')}
        ${choose('sort', ['Lowest score', 'Highest score', 'Longest', 'Shortest'], 'Sort by')}${choose('ais', ['Any AIS', ...new Set(AIS)], 'AIS')}
        ${choose('size', ['Any length', 'Under 20 m', '20 m and over'], 'Length')}
        ${ui.picked.size ? `<span class="row">${ui.picked.size} chosen ${button('many', 'Accept', { id: 'accepted' })}${button('many', 'Decline', { id: 'declined' })}</span>` : ''}
        <span class="row soft keys push"><kbd>A</kbd>accept <kbd>D</kbd>decline <kbd>Z</kbd>undo</span></div>
      <div class="grid" id="grid"></div><div class="pages"></div></div>`;
    const shown = filtered();
    if (shown.length && !shown.some((s) => s.id === ui.ship)) ui.ship = shown[0].id;
    ui.fit = pages('gallery', $('#grid'), shown, (s) => `<div class="tile ${s.review}" aria-selected="${s.id === ui.ship}">
      ${picture(s, `data-act="pick" data-id="${s.id}" aria-label="Ship ${s.id}"`)}
      <input class="tick" type="checkbox" data-pick="${s.id}" aria-label="Choose ship ${s.id}" ${ui.picked.has(s.id) ? 'checked' : ''}>
      ${s.review === 'to review' ? '' : `<span class="mark">${s.review === 'accepted' ? '✓ accepted' : '✕ declined'}</span>`}
      <footer><div class="cut"><b>${s.score ? `${s.score}%` : 'by hand'}</b> ${s.length} m, ${s.moving ? 'moving' : 'standing'}</div>
      <div class="row">${button('decide', '✓', { id: `${s.id}:accepted`, off: s.review === 'accepted', name: 'Accept' })}${button('decide', '✕', { id: `${s.id}:declined`, off: s.review === 'declined', name: 'Decline' })}${button('find', 'Map', { id: s.id })}</div></footer></div>`, 11, 13);
    if (!shown.length) $('#grid').innerHTML = '<p class="soft">No ships match these filters.</p>';
  },

  options() {
    const flag = (name, about, control) => `<div class="set"><div>${name}<small>${about}</small></div><div class="row">${control}</div></div>`;
    const check = (on = true) => `<input type="checkbox" ${on ? 'checked' : ''} aria-label="On">`;
    const keep = (value) => `<b>${value}</b>`;
    const tabs = {
      General: () => flag('Colours', 'Light, dark, or the same as Windows', choose('theme', ['Match Windows', 'Light', 'Dark'], 'Colours'))
        + flag('Internet', 'Turned off, the app contacts nothing outside this computer', button('mode', ui.online ? 'Turn off' : 'Turn on'))
        + flag('Copy added images', 'Otherwise they stay in their own folder. Originals are never changed', `<input type="checkbox" id="copy" data-flag="copy" ${ui.copy ? 'checked' : ''} aria-label="Copy">`)
        + flag('Map background', 'Coastline package, version 1. You can add an orthophoto', button('soon', 'Add orthophoto')),
      Detection: () => flag('Runs on', 'Chosen automatically when the app starts', keep('Processor, 14 cores'))
        + flag('Sentinel-1 model', 'Cut-off 70%', keep('Skylight')) + flag('Sentinel-2 model', 'Cut-off 80%', keep('Skylight')) + flag('Landsat model', 'Cut-off 70%, then a second look at each ship', keep('Skylight'))
        + flag('Remove shore waves', 'Drops breaking waves close to the coast', check()) + flag('Remove known platforms', 'Oil and gas platforms and wind turbines', check()),
      'AIS data': () => flag('AIS file', 'CSV, shapefile, GeoPackage or GeoJSON', button('ais', 'Add file')) + flag('Compare with ships', 'Matches by position, length and heading at the image time', check()),
      Storage: () => flag('Library', 'D:\\Ship finder\\Library', keep('212 GB free')) + flag('Backup', 'Last one today at 08:00', button('soon', 'Back up now')) + flag('Shapefiles', 'Saved beside the library, named after each image', button('soon', 'Change folder')),
      Shortcuts: () => [['Accept ship', 'A'], ['Decline ship', 'D'], ['Undo', 'Z'], ['Next or previous ship', '→ ←'], ['Show ship on the map', 'M'], ['Home, Map, Gallery, Settings', '1 2 3 4']].map(([a, k]) => `<div class="set"><div>${a}</div><div class="row">${k.split(' ').map((x) => `<kbd>${x}</kbd>`).join('')}</div></div>`).join(''),
      'Self-test': () => flag('Last test', 'Checks the models, the processor, the graphics card and the disk', keep(ui.tested ? 'Passed just now' : 'Passed on 21 December')) + flag('Run it again', 'Takes about two minutes and writes a one-page report', button('test', 'Start test', { kind: 'main' })),
    };
    $('#screen').innerHTML = `<div class="options"><aside>${Object.keys(tabs).map((t) => button('tab', t, { id: t, on: t === ui.tab })).join('')}</aside><section><h2>${ui.tab}</h2>${tabs[ui.tab]()}</section></div>`;
  },
};

function note(image) {
  if (image.state === 'needs review') return `${count('to review')} of ${ships.length} ships to review`;
  if (image.state === 'reviewed') return 'Every ship reviewed. Shapefile saved';
  if (image.state === 'running') return `Finding ships, ${Math.floor(image.done)}%, about ${Math.max(1, Math.ceil((100 - image.done) / 6))} min left`;
  if (image.state === 'paused') return `Paused at ${Math.floor(image.done)}%. Nothing is lost`;
  if (image.state === 'failed') return 'Band 6 is missing. Download the image again, then add it';
  if (image.state === 'stopped') return 'Stopped. Start it to run from the beginning';
  return 'Waiting for its turn';
}

function picture(ship, attributes = '') {
  if (ship.pic === null) return `<button class="pic hand" ${attributes}>Added by hand</button>`;
  const place = `background-position:${(ship.pic % 12) / 11 * 100}% ${Math.floor(ship.pic / 12) / 5 * 100}%`;
  return attributes ? `<button class="pic" style="${place}" ${attributes}></button>` : `<div class="pic" style="${place}"></div>`;
}

function filtered() {
  const order = { 'Lowest score': (a, b) => a.score - b.score, 'Highest score': (a, b) => b.score - a.score, Longest: (a, b) => b.length - a.length, Shortest: (a, b) => a.length - b.length };
  return ships.filter((s) => (ui.review === 'All' || s.review === ui.review) && (ui.motion === 'Any motion' || s.moving === (ui.motion === 'Moving'))
    && (ui.ais === 'Any AIS' || s.ais === ui.ais) && (ui.size === 'Any length' || (s.length < 20) === (ui.size === 'Under 20 m'))).sort(order[ui.sort]);
}

function card() {
  const ship = ships.find((s) => s.id === ui.ship);
  if (ui.layersOpen) {
    $('#card').innerHTML = `<div class="card top"><h3>Layers</h3>${Object.keys(ui.layers).map((l) => `<label><input type="checkbox" data-layer="${l}" ${ui.layers[l] ? 'checked' : ''}>${l}</label>`).join('')}
      <label>Bands ${choose('band', ['True colour', 'Near infrared'], 'Bands')}</label><label>Contrast <input type="range" id="contrast" min="60" max="220" value="${ui.contrast}"></label></div>`;
  } else if (ship) {
    $('#card').innerHTML = `<div class="card"><div class="ship">${picture(ship)}<dl><dt>Score</dt><dd>${ship.score ? `${ship.score}%` : 'by hand'}</dd><dt>Length</dt><dd>${ship.length} m</dd>
      <dt>Motion</dt><dd>${ship.moving ? 'moving' : 'standing'}</dd><dt>AIS</dt><dd>${ship.ais}</dd><dt>Review</dt><dd>${ship.review}</dd></dl></div>
      <div class="row">${button('decide', 'Accept', { id: `${ship.id}:accepted`, kind: 'main', off: ship.review === 'accepted' })}${button('decide', 'Decline', { id: `${ship.id}:declined`, off: ship.review === 'declined' })}${button('gallery', 'Gallery', { kind: 'extra push' })}</div></div>`;
  } else {
    const image = imageBy(ui.image);
    $('#card').innerHTML = `<div class="card"><h3>${image.sat}, ${image.time} UTC</h3><span class="soft">${note({ ...image, ...(image.state === 'new' && { state: 'stopped' }) }).replace('Stopped. Start it to run from the beginning', image.state === 'new' ? 'Not searched for ships yet' : 'Stopped. Start it to run from the beginning')}</span><div class="row" style="flex-wrap:wrap">${jobButtons(image)}</div></div>`;
  }
}

/* Map drawing. One unit is one 10 m pixel of the first image. */
const art = {};
for (const file of ['coast.jpg', 'scene-1.jpg', 'scene-2.jpg', 'scene-3.jpg', 'ships.jpg']) {
  art[file] = new Image();
  art[file].onload = () => ui.screen === 'map' && paint();
  art[file].src = file;
}
let drag = null;
const place = (x, y) => ({ lat: (1700040 - y * 10) / 110564, lon: 51 - (100040 - x * 10) / (111275 * Math.cos((1700040 - y * 10) / 110564 * Math.PI / 180)) });

function fitMap() {
  const canvas = $('#canvas');
  const sharp = devicePixelRatio || 1;
  canvas.width = canvas.clientWidth * sharp;
  canvas.height = canvas.clientHeight * sharp;
  view.zoom ||= Math.max(canvas.clientWidth / 1900, canvas.clientHeight / 1380);
  canvas.classList.toggle('draw', ui.tool !== 'move');
  paint();
}
const toScreen = (x, y) => [(x - view.x) * view.zoom + $('#canvas').clientWidth / 2, (y - view.y) * view.zoom + $('#canvas').clientHeight / 2];
const toWorld = (px, py) => [(px - $('#canvas').clientWidth / 2) / view.zoom + view.x, (py - $('#canvas').clientHeight / 2) / view.zoom + view.y];

function paint() {
  const canvas = $('#canvas');
  if (!canvas) return;
  const c = canvas.getContext('2d');
  const text = parseFloat(getComputedStyle(document.documentElement).fontSize);
  c.setTransform(devicePixelRatio || 1, 0, 0, devicePixelRatio || 1, 0, 0);
  c.fillStyle = '#20344f';
  c.fillRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  const put = (file, x, y, w, h) => { const [a, b] = toScreen(x, y); if (art[file].naturalWidth) c.drawImage(art[file], a, b, w * view.zoom, h * view.zoom); };
  if (ui.layers.Images) {
    const look = [Number(ui.contrast) !== 100 && `contrast(${ui.contrast}%)`, ui.band === 'Near infrared' && 'hue-rotate(150deg)'].filter(Boolean);
    c.filter = look.join(' ') || 'none';
    for (const i of images) if (i.pic && (i.id === ui.image || i.id === 1)) {
      c.save(); outline(c, i.shape); c.clip(); put(i.pic, ...i.at, 10980, 10980); c.restore();
      if (i.id === 1) put('coast.jpg', 9000, 2200, 1980, 1400);
    }
    // Close up, show the detailed pictures of the ships over the coarser image.
    if (view.zoom > 1 && art['ships.jpg'].naturalWidth) {
      c.globalCompositeOperation = 'lighten';
      for (const s of ships) if (s.pic !== null) c.drawImage(art['ships.jpg'], s.pic % 12 * 128 + 34, Math.floor(s.pic / 12) * 128 + 34, 60, 60, ...toScreen(s.x - 9.4, s.y - 9.4), 18.8 * view.zoom, 18.8 * view.zoom);
      c.globalCompositeOperation = 'source-over';
    }
    c.filter = 'none';
  }
  c.font = `600 ${text}px "Segoe UI", system-ui, sans-serif`;
  if (ui.layers.Footprints) for (const i of images) {
    const on = i.id === ui.image;
    outline(c, i.shape);
    c.setLineDash(['new', 'queued'].includes(i.state) ? [8, 6] : []);
    c.lineWidth = on ? 3 : 1.5; c.strokeStyle = on ? '#ffd9b5' : '#c4d2e0'; c.stroke(); c.setLineDash([]);
    if (on && view.zoom < .25) { const [x, y] = toScreen(...i.shape[3]); label(c, `${i.sat}: ${stateText(i)}`, x + 8, y - 10); }
  }
  const zoomed = view.zoom > .12;
  if (ui.layers.Ships && !zoomed) {
    const [x, y] = toScreen(9600, 3300); c.beginPath(); c.arc(x, y, text * 1.3, 0, 7); c.fillStyle = '#f4c59d'; c.fill();
    c.fillStyle = '#10213a'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText(ships.length, x, y); c.textAlign = 'start'; c.textBaseline = 'alphabetic';
  }
  if (zoomed) for (const s of ships) {
    const [x, y] = toScreen(s.x, s.y);
    if (ui.layers.AIS && s.ais === 'matched') { c.beginPath(); c.moveTo(x + 14, y - 20); c.lineTo(x + 20, y - 8); c.lineTo(x + 8, y - 8); c.closePath(); c.fillStyle = '#8fe0ff'; c.fill(); }
    if (!ui.layers.Ships || (s.review === 'declined' && s.id !== ui.ship)) continue;
    const r = Math.max(s.id === ui.ship ? 13 : 9, 9 * view.zoom);
    c.strokeStyle = '#0c1b2e'; c.lineWidth = 5; mark(c, s, x, y, r); c.strokeStyle = s.id === ui.ship ? '#ffb877' : s.review === 'accepted' ? '#8ff0cf' : '#ffffff'; c.lineWidth = 2; mark(c, s, x, y, r);
  }
  for (const [shape, colour] of [[ui.area, '#f4c59d'], [ui.ruler, '#ffffff']]) if (shape) {
    const [a, b] = toScreen(shape[0], shape[1]), [d, e] = toScreen(shape[2], shape[3]);
    c.strokeStyle = colour; c.lineWidth = 2.5; c.beginPath();
    if (shape === ui.area) c.rect(a, b, d - a, e - b); else { c.moveTo(a, b); c.lineTo(d, e); label(c, `${(Math.hypot(shape[2] - shape[0], shape[3] - shape[1]) / 100).toFixed(1)} km`, d + 8, e); }
    c.stroke();
  }
  const step = [.05, .1, .2, .5, 1, 2, 5, 10, 20, 50, 100].find((km) => km * 100 * view.zoom > 60) || 200;
  $('#far').textContent = step < 1 ? `${step * 1000} m` : `${step} km`;
  $('#scale').style.width = `${step * 100 * view.zoom}px`;
  where(view.x, view.y);
}
const outline = (c, shape) => { c.beginPath(); shape.forEach((p, i) => c[i ? 'lineTo' : 'moveTo'](...toScreen(...p))); c.closePath(); };
function mark(c, s, x, y, r) {
  c.beginPath();
  if (s.hand) { c.moveTo(x, y - r); c.lineTo(x + r, y); c.lineTo(x, y + r); c.lineTo(x - r, y); c.closePath(); } else if (s.review === 'accepted') c.arc(x, y, r, 0, 7); else c.rect(x - r, y - r, 2 * r, 2 * r);
  c.stroke();
}
function label(c, text, x, y) {
  const w = c.measureText(text).width; c.fillStyle = '#0c1b2ed0'; c.fillRect(x - 5, y - 17, w + 10, 24); c.fillStyle = '#fff'; c.fillText(text, x, y); c.beginPath();
}
const where = (x, y) => { const p = place(x, y); $('#where').textContent = `${p.lat.toFixed(4)}° N, ${p.lon.toFixed(4)}° E`; };

function zoomBy(factor, px = $('#canvas').clientWidth / 2, py = $('#canvas').clientHeight / 2) {
  const [x, y] = toWorld(px, py);
  view.zoom = Math.min(12, Math.max(.012, view.zoom * factor));
  const [a, b] = toWorld(px, py);
  view.x += x - a; view.y += y - b; paint();
}
const screen = $('#screen');
const spot = (e) => { const box = $('#canvas').getBoundingClientRect(); return [e.clientX - box.left, e.clientY - box.top]; };
screen.addEventListener('wheel', (e) => { if (e.target.id === 'canvas') { e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.25 : .8, ...spot(e)); } }, { passive: false });
screen.addEventListener('pointerdown', (e) => {
  if (e.target.id !== 'canvas') return;
  e.target.setPointerCapture(e.pointerId);
  const [px, py] = spot(e); drag = { px, py, x: view.x, y: view.y, from: toWorld(px, py), moved: false };
});
screen.addEventListener('pointermove', (e) => {
  if (e.target.id !== 'canvas') return;
  const [px, py] = spot(e), at = toWorld(px, py);
  if (!drag) { where(...at); return; }
  drag.moved ||= Math.hypot(px - drag.px, py - drag.py) > 4;
  if (ui.tool === 'move') { view.x = drag.x - (px - drag.px) / view.zoom; view.y = drag.y - (py - drag.py) / view.zoom; } else if (ui.tool === 'area') ui.area = [...drag.from, ...at]; else ui.ruler = [...drag.from, ...at];
  paint();
});
screen.addEventListener('pointerup', (e) => {
  if (!drag) return;
  const { from, moved } = drag, [px, py] = spot(e), to = toWorld(px, py); drag = null;
  if (ui.tool === 'move') {
    if (moved) return;
    const near = ships.map((s) => [Math.hypot(toScreen(s.x, s.y)[0] - px, toScreen(s.x, s.y)[1] - py), s]).sort((a, b) => a[0] - b[0])[0];
    ui.ship = near[0] < 22 && view.zoom > .12 ? near[1].id : null; card(); paint(); return;
  }
  if (moved && ui.tool === 'area') { ui.useArea = true; say('Only this area will be searched.'); }
  if (moved && ui.tool === 'ship') {
    const p = place((from[0] + to[0]) / 2, (from[1] + to[1]) / 2);
    const ship = { id: ships.length + 1, pic: null, x: (from[0] + to[0]) / 2, y: (from[1] + to[1]) / 2, ...p, score: null, length: Math.max(1, Math.round(Math.hypot(to[0] - from[0], to[1] - from[1]) * 10)), heading: 0, moving: false, ais: 'no match', review: 'accepted', hand: true };
    ships.push(ship); ui.ship = ship.id; ui.ruler = null; undo.push(() => { ships.splice(ships.indexOf(ship), 1); ui.ship = null; }); say('Ship added to the shapefile.', true);
  }
  if (ui.tool !== 'ruler') ui.tool = 'move';
  draw();
});

/* Actions */
let quiet;
function say(text, canUndo) {
  $('#toast').innerHTML = esc(text) + (canUndo ? button('undo', 'Undo') : '');
  $('#toast').className = 'on'; clearTimeout(quiet); quiet = setTimeout(() => { $('#toast').className = ''; }, 4500);
}
function decide(ids, review) {
  const before = ids.map((id) => ships.find((s) => s.id === id)).map((s) => [s, s.review]);
  const list = filtered(), here = list.findIndex((s) => s.id === ui.ship);
  before.forEach(([s]) => { s.review = review; });
  undo.push(() => { before.forEach(([s, old]) => { s.review = old; }); ui.ship = ids[0]; });
  if (ui.screen === 'gallery' && ids.includes(ui.ship)) { const next = list.slice(here + 1).find((s) => !ids.includes(s.id)) || list.find((s) => !ids.includes(s.id)); if (next) ui.ship = next.id; }
  imageBy(1).state = count('to review') ? 'needs review' : 'reviewed';
  say(review === 'declined' ? `${ids.length > 1 ? `${ids.length} ships` : 'Ship'} removed from the shapefile.` : `${ids.length > 1 ? `${ids.length} ships` : 'Ship'} accepted.`, true);
  draw();
}
function ask(html) { $('#dialog').innerHTML = `<form method="dialog">${html}</form>`; $('#dialog').showModal(); }
const close = '<button value="no">Cancel</button>';
let onYes = null;

const actions = {
  go(id) { ui.screen = id; draw(); },
  mode() { ui.online = !ui.online; say(ui.online ? 'Online: search and online maps are available.' : 'Air-gapped: nothing leaves this computer.'); draw(); },
  turn(id) { const [name, by] = id.split(':'); ui.page[name] = (ui.page[name] || 0) + Number(by); if (name === 'gallery') { const s = filtered()[ui.page[name] * ui.fit.per]; if (s) ui.ship = s.id; } draw(); },
  show(id) {
    ui.image = Number(id); ui.ship = null; ui.screen = 'map';
    const xs = imageBy(ui.image).shape.map((p) => p[0]), ys = imageBy(ui.image).shape.map((p) => p[1]);
    view.x = (Math.min(...xs) + Math.max(...xs)) / 2; view.y = (Math.min(...ys) + Math.max(...ys)) / 2; draw();
    view.zoom = .86 * Math.min($('#canvas').clientWidth / (Math.max(...xs) - Math.min(...xs)), $('#canvas').clientHeight / (Math.max(...ys) - Math.min(...ys))); paint();
  },
  tool(id) { ui.tool = id; ui.ruler = null; const help = { area: 'Drag across the map to draw the area.', ship: 'Zoom in, then drag along the ship from bow to stern.', ruler: 'Drag between two points.' }[id]; if (help) say(help); draw(); },
  layers() { ui.layersOpen = !ui.layersOpen; draw(); },
  zoom(id) { zoomBy(Number(id)); },
  start() { ui.ticked.forEach((id) => { imageBy(id).state = 'queued'; imageBy(id).done = 0; }); say(`${ui.ticked.size} added to the queue.`); ui.ticked.clear(); draw(); },
  job(id) {
    const [number, what] = id.split(':'), image = imageBy(Number(number));
    if (what === 'Delete') {
      const n = image.id === 1 ? `its ${ships.length} ships and its shapefile` : 'its unfinished results';
      ask(`<h2>Delete this work?</h2><p>This removes the job, ${n}. The image itself stays.</p><div class="row">${close}<button class="bad" value="yes">Delete</button></div>`);
      onYes = () => { image.state = 'new'; image.done = 0; if (image.id === 1) { ships.length = 0; ui.ship = null; undo.length = 0; } draw(); };
      return;
    }
    if (what === 'Pause') image.state = 'paused';
    if (what === 'Resume') image.state = 'running';
    if (what === 'Start') { image.state = 'queued'; image.done = 0; }
    if (what === 'Stop') image.state = 'stopped';
    draw();
  },
  decide(id) { const [number, review] = id.split(':'); decide([Number(number)], review); },
  many(review) { const ids = [...ui.picked]; ui.picked.clear(); decide(ids, review); },
  undo() { undo.pop()?.(); imageBy(1).state = count('to review') ? 'needs review' : 'reviewed'; $('#toast').className = ''; draw(); },
  pick(id) { ui.ship = Number(id); draw(); },
  find(id) { const s = ships.find((x) => x.id === Number(id)); ui.ship = s.id; ui.image = 1; ui.layersOpen = false; ui.screen = 'map'; view.x = s.x; view.y = s.y; view.zoom = 6; draw(); },
  gallery() { ui.screen = 'gallery'; ui.review = 'All'; const at = () => filtered().findIndex((s) => s.id === ui.ship); draw(); ui.page.gallery = Math.floor(at() / ui.fit.per); draw(); },
  review() { ui.review = count('to review') ? 'to review' : 'All'; ui.screen = 'gallery'; draw(); },
  tab(id) { ui.tab = id; draw(); },
  test() { ui.tested = true; say('Self-test passed.'); draw(); },
  soon() { say('This button does nothing in the mock-up.'); },
  export() { say(`Shapefile saved with ${count('accepted') + count('to review')} ships. Declined ships are left out.`); },
  add() {
    ask(`<h2>Add images</h2><div class="drop"><b>Drop files or folders here</b><span class="soft">Sentinel-1, Sentinel-2, Landsat 8 and Landsat 9</span><button value="yes" class="main">Choose files</button></div>
      <label><input type="checkbox" id="copy" data-flag="copy" ${ui.copy ? 'checked' : ''}>Copy them into the library</label><div class="row">${close}</div>`);
    onYes = () => { const id = images.length + 1; images.push({ id, sat: 'Sentinel-2', time: '2024-12-01 07:02', state: 'new', shape: square(0, 0) }); ui.ticked.add(id); ui.page.images = 99; ui.screen = 'map'; say('Recognised as Sentinel-2. It is ticked and ready to start.'); draw(); };
  },
  search() {
    ask(`<h2>Search for images</h2><div class="row"><span>${ui.area ? 'Area: the one drawn on the map' : 'Area: the part of the map now in view'}</span><button value="area" class="plain push">Draw an area</button></div>
      <div class="two"><label>From<input type="date" id="from" value="2024-12-01"></label><label>To<input type="date" id="to" value="2024-12-22"></label>
      <label>Satellite<select id="sat"><option>All</option><option>Sentinel-1</option><option>Sentinel-2</option><option>Landsat 8 and 9</option></select></label><label>Cloud, at most<select id="cloud"><option>20%</option><option>40%</option><option>Any</option></select></label></div>
      <div class="list">${[['Sentinel-2, 2024-12-16 07:03 UTC', 'cloud 4%, 780 MB, covers all of the area'], ['Sentinel-1, 2024-12-20 14:51 UTC', '1.7 GB, covers all, already added'], ['Landsat 9, 2024-12-02 07:08 UTC', 'cloud 11%, 1.1 GB, covers 82%']].map(([a, b], i) => `<label class="item"><input type="checkbox" ${i ? '' : 'checked'} ${i === 1 ? 'disabled' : ''}><span class="name"><b>${a}</b><span class="soft">${b}</span></span></label>`).join('')}</div>
      <div class="row">${close}<button value="yes" class="main">Download chosen</button></div>`);
    onYes = (value) => { if (value === 'area') { ui.screen = 'map'; actions.tool('area'); } else say('In the app, the download would start here.'); };
  },
  ais() {
    ask(`<h2>Add AIS data</h2><p class="soft">These columns were found in ais_december.csv. Correct any that are wrong.</p><div class="two">${[['Ship number', 'MMSI'], ['Time', 'BaseDateTime'], ['Latitude', 'LAT'], ['Longitude', 'LON'], ['Speed', 'SOG'], ['Course', 'COG']].map(([a, b]) => `<label>${a}<select><option>${b}</option><option>Not in this file</option></select></label>`).join('')}</div>
      <label>Times are in <select><option>UTC</option><option>Local time</option></select></label><div class="row">${close}<button value="yes" class="main">Add and compare</button></div>`);
    onYes = () => { ui.layers.AIS = true; say('AIS added. Matched ships show a triangle on the map.'); draw(); };
  },
};
$('#dialog').addEventListener('close', (e) => { if (e.target.open) return; const value = e.target.returnValue; const run = onYes; onYes = null; e.target.returnValue = ''; if (['yes', 'area'].includes(value)) run?.(value); });

document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-act]');
  if (b && !b.disabled) actions[b.dataset.act](b.dataset.id);
});
document.addEventListener('change', ({ target: t }) => {
  if (t.dataset.key) { ui[t.dataset.key] = t.value; ui.page.gallery = 0; if (t.dataset.key === 'band') paint(); else draw(); }
  if (t.dataset.flag) ui[t.dataset.flag] = t.checked;
  if (t.dataset.layer) { ui.layers[t.dataset.layer] = t.checked; paint(); }
  for (const [name, set] of [['tick', ui.ticked], ['pick', ui.picked]]) if (t.dataset[name]) { set[t.checked ? 'add' : 'delete'](Number(t.dataset[name])); draw(); }
});
document.addEventListener('input', (e) => { if (e.target.id === 'contrast') { ui.contrast = e.target.value; paint(); } });
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey || $('#dialog').open || /SELECT|INPUT/.test(e.target.tagName)) return;
  const key = e.key.toLowerCase();
  if ('1234'.includes(key)) actions.go(['home', 'map', 'gallery', 'options'][key - 1]);
  const reviewing = ui.screen === 'gallery' || ui.screen === 'map';
  if (reviewing && key === 'z' && undo.length) actions.undo();
  if (reviewing && ui.ship && (key === 'a' || key === 'd')) decide([ui.ship], key === 'a' ? 'accepted' : 'declined');
  if (ui.screen === 'gallery' && key === 'm' && ui.ship) actions.find(ui.ship);
  if (ui.screen === 'gallery' && /^arrow/.test(key)) {
    const list = filtered(), by = { arrowright: 1, arrowleft: -1, arrowdown: ui.fit.columns, arrowup: -ui.fit.columns }[key];
    const at = Math.min(list.length - 1, Math.max(0, list.findIndex((s) => s.id === ui.ship) + by));
    if (list[at]) { ui.ship = list[at].id; ui.page.gallery = Math.floor(at / ui.fit.per); draw(); }
  }
  if (e.target.id === 'canvas') {
    const move = { arrowright: [1, 0], arrowleft: [-1, 0], arrowdown: [0, 1], arrowup: [0, -1] }[key];
    if (move) { view.x += move[0] * 80 / view.zoom; view.y += move[1] * 80 / view.zoom; paint(); }
    if (key === '+' || key === '=') zoomBy(1.5); if (key === '-') zoomBy(1 / 1.5);
  }
});

function draw() {
  const held = document.activeElement?.dataset ?? {}, act = held.act, id = held.id;
  document.documentElement.dataset.theme = { Light: 'light', Dark: 'dark' }[ui.theme] || '';
  document.querySelectorAll('nav [data-id]').forEach((b) => b.toggleAttribute('aria-current', false));
  $(`nav [data-id=${ui.screen}]`).setAttribute('aria-current', 'page');
  $('#mode').textContent = ui.online ? 'Online' : 'Air-gapped';
  $('#mode').setAttribute('aria-label', `${ui.online ? 'Online' : 'Air-gapped'}. Press to change`);
  if (ui.screen === 'gallery') screens.gallery(); else screens[ui.screen]();
  if (act) [...screen.querySelectorAll(`[data-act="${act}"]`)].find((b) => b.dataset.id === id)?.focus();
}
let pressed = false;
for (const [event, down] of [['pointerdown', true], ['pointerup', false], ['pointercancel', false]]) window.addEventListener(event, () => { pressed = down; }, true);
setInterval(() => {
  if (pressed) return; // Redrawing now would lose the click.
  const now = images.find((i) => i.state === 'running');
  if (now) { now.done = Math.min(100, now.done + .7); if (now.done === 100) { now.state = 'reviewed'; say(`${now.sat}, ${now.time.slice(0, 10)}: finished.`); } } else { const next = images.find((i) => i.state === 'queued'); if (next) { next.state = 'running'; next.done = 0; } }
  if ((ui.screen === 'home' || ui.screen === 'map') && !drag && !$('#dialog').open && !/SELECT|INPUT/.test(document.activeElement?.tagName)) draw();
}, 2000);
new ResizeObserver(() => draw()).observe(document.body);
draw();
