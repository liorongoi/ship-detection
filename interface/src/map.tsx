import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type Image, type Line, type Ship } from './api';
import { type Adjustment, aisKey, Chart, covers, type LayerName, type Layers, type Tool } from './chart';
import { useKeys } from './gallery';
import { SearchPanel } from './online';
import { Bar, imageName, JobButtons, note, stateText } from './jobs';
import { GroupHead, GroupOf, lines, useGroupChoice } from './groups';
import { Pages } from './pages';
import { type Ships, useApp, useKept } from './state';
import { AIS, AIS_SHIP, BASIS, coordinates, distance, FALSE, FLAG, metres, percent, REMOVED, REVIEW, SATELLITE, time, TYPE, VIEW, WORKFLOW } from './text';
import { many, t, word } from './language';

const START: Layers = {
  picture: { on: true, strength: 1 },
  footprints: { on: true, strength: 1 },
  ships: { on: true, strength: 1 },
  ais: { on: true, strength: 1 },
  removed: { on: false, strength: 1 },
  hidden: { on: true, strength: 0.7 },
  fixed: { on: false, strength: 1 },
  orthophotos: { on: true, strength: 1 },
  seamarks: { on: false, strength: 1 },
  background: { on: true, strength: 1 },
};
const PLAIN: Adjustment = { brightness: 0, contrast: 0, saturation: 0 };
const LAYER_NAME: Record<LayerName, string> = {
  picture: t`Chosen image`, footprints: t`Image outlines`, ships: t`Ships`, ais: 'AIS', removed: t`Removed detections`, hidden: t`Hidden by clouds`, fixed: t`Platforms and turbines`, orthophotos: t`Orthophotos`, seamarks: t`Sea marks`, background: t`Map background`,
};
const HELP: Partial<Record<Tool, string>> = {
  area: t`Drag for a rectangle, or click corner by corner and double-click to finish. Drag a corner to change it.`, ruler: t`Drag between two points.`, ship: t`Drag along each ship, from its stern to its bow. Press Esc when you are done.`,
};
const REDRAW = t`Drag along the ship, from its stern to its bow.`;

export function MapScreen({ dark }: { dark: boolean }) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const tools = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  /** The ship that is drawn again, and the tool to go back to after it. */
  const [correcting, setCorrecting] = useState<{ id: string; after: Tool } | null>(null);
  const [aisAt, setAisAt] = useState<string | null>(null);
  const [tool, setTool] = useState<Tool>('move');
  const [layers, setLayers] = useState(START);
  const [layersOpen, setLayersOpen] = useState(false);
  const [view, setView] = useState<string | null>(null);
  const [auto, setAuto] = useKept<'on' | 'off'>('auto', 'off');
  const [adjusting, setAdjusting] = useState(false);
  const [adjustment, setAdjustment] = useState(PLAIN);
  const [base, setBase] = useKept<Base>('base', 'plain');
  const back = (event: KeyboardEvent) => { if (!event.repeat) app.go('gallery'); };
  const choose = (next: Tool) => { setTool(next); setCorrecting(null); };
  const online = app.status?.air_gapped === false;
  const switchMarks = () => app.setMarks(!app.marks);
  useKeys({ m: back, g: back, h: switchMarks, BracketLeft: () => chart?.zoom(-1), BracketRight: () => chart?.zoom(1), ...(tool !== 'move' && { Escape: () => choose('move') }) });
  const searching = online && app.search.open;
  const [outlines, setOutlines] = useKept<'all' | 'one'>('outlines', 'all');
  const [place, setPlace] = useState({ lat: 0, lng: 0, metres: 1 });
  const image = app.images.find((i) => i.id === app.imageId);
  const shown = image && (view && image.views.includes(view) ? view : image.views[0]);

  const alone = outlines === 'one';
  const pointed = searching ? app.search.found?.find((f) => f.id === app.search.pointed) : undefined;
  // Until an image is chosen, all outlines stay, so that the map is not empty.
  const outlined = useMemo(() => (alone && pointed ? [] : alone && image ? [image] : app.images), [alone, pointed, image, app.images]);
  const foundOutlined = useMemo(() => (!searching ? [] : alone && pointed ? [pointed] : app.search.found ?? []), [searching, alone, pointed, app.search.found]);

  /** The image whose ships are shown. Null for all, and empty for a found image, which has none yet. */
  const only = !alone ? null : pointed ? '' : image?.id ?? null;
  const ships = useMemo(() => shipsOf(app.ships, only), [app.ships, only]);
  const ais = useMemo(() => shipsOf(app.ais, only), [app.ais, only]);

  const chosen = ships.features.find((f) => f.properties!.id === app.shipId);
  /** Whether an orthophoto of the operator shows the chosen ship, or else a part of the image. */
  const own = app.orthophotos.some(({ bounds: [west, south, east, north] }) => {
    const [x, y] = chosen?.geometry.coordinates ?? [];
    if (x !== undefined && y !== undefined) return x >= west! && x <= east! && y >= south! && y <= north!;
    const ring = (image?.footprint as { coordinates: [number, number][][] } | undefined)?.coordinates[0] ?? [];
    const [xs, ys] = [ring.map((p) => p[0]), ring.map((p) => p[1])];
    return Math.min(...xs) < east! && Math.max(...xs) > west! && Math.min(...ys) < north! && Math.max(...ys) > south!;
  });
  const photo = layers.orthophotos.on && (own || (online && base === 'satellite'));
  /** Changes between the map and the photo from above, which lie under the satellite image. */
  const lookUnder = (wanted: 'map' | 'photo') => {
    if (wanted === 'photo' && !own && !online) {
      app.say(t`No orthophoto shows this place. Add one in Settings, or allow the online maps there.`);
      return;
    }
    // Without an own orthophoto, the online satellite map takes its place.
    if (wanted === 'map' && base === 'satellite') setBase('plain');
    if (wanted === 'photo' && !own) setBase('satellite');
    setLayers((l) => ({
      ...l, orthophotos: { ...l.orthophotos, on: wanted === 'photo' },
      // A solid image would hide the change.
      picture: { ...l.picture, strength: l.picture.on ? Math.min(l.picture.strength, 0.5) : l.picture.strength },
    }));
  };
  const clear = layers.picture.on ? Math.round(100 - layers.picture.strength * 100) : 100;

  const draw = async (line: Line) => {
    if (correcting) {
      choose(correcting.after);
      await app.attempt(() => api.changeShip(correcting.id, { line }));
      return;
    }
    const middle: [number, number] = [(line.stern[0] + line.bow[0]) / 2, (line.stern[1] + line.bow[1]) / 2];
    if (!image || !covers(image, middle)) {
      app.say(t`First choose the image that shows this ship, in the list.`);
      return;
    }
    await app.attempt(async () => {
      app.setShip((await api.drawShip(image.id, line)).id);
      if (app.images.filter((i) => covers(i, middle)).length > 1) app.say(t`Several images cover this place. The ship was added to the chosen one, ${imageName(image)}.`);
    });
  };
  const heard = useRef({ ...app, draw });
  heard.current = { ...app, draw };
  useEffect(() => {
    const made = new Chart(host.current!, dark ? 'dark' : 'light', {
      ship: (id) => { setAisAt(null); heard.current.setShip(id); },
      ais: (key) => { heard.current.setShip(null); setAisAt(key); },
      image: (id) => heard.current.show(id),
      found: (id) => heard.current.setSearch({ pointed: id }),
      area: (area) => { heard.current.setArea(area); setTool('move'); },
      line: (line) => void heard.current.draw(line),
      moved: (at, metres) => setPlace({ lat: at.lat, lng: at.lng, metres }),
    });
    setChart(made);
    return () => made.close();
  }, [dark]);

  useEffect(() => chart?.setOrthophotos(app.orthophotos), [chart, app.orthophotos]);
  useEffect(() => chart?.setOnlineMaps(online && base !== 'plain' ? base : null, online && layers.seamarks.on), [chart, online, base, layers.seamarks.on, app.orthophotos]);
  useEffect(() => chart?.setFound(foundOutlined, app.search.ticked, app.search.pointed), [chart, foundOutlined, app.search.ticked, app.search.pointed]);
  useEffect(() => chart?.setImages(outlined, app.imageId, (id) => {
    const job = app.jobOf(id);
    return job && ['running', 'paused'].includes(job.state) ? ` ${Math.floor(job.progress * 100)}%` : '';
  }), [chart, outlined, app.imageId, app.now.jobs]);
  useEffect(() => chart?.setAuto(auto === 'on'), [chart, auto]);
  useEffect(() => chart?.setPicture(image, shown ?? ''), [chart, image, shown]);
  // After the picture, which is a new layer for each image.
  useEffect(() => chart?.setLayers(layers, app.marks), [chart, layers, app.marks, shown, image?.id, app.orthophotos, online, base]);
  useEffect(() => chart?.adjust(adjustment), [chart, image, shown, adjustment]);
  useEffect(() => chart?.setShips(ships, app.shipId), [chart, ships, app.shipId]);
  useEffect(() => { if (!app.shipId) chart?.mark(ais.features.find((f) => aisKey(f.properties) === aisAt)); }, [chart, ships, ais, app.shipId, aisAt]);
  useEffect(() => chart?.showBoxes(app.boxes), [chart, app.boxes]);
  useEffect(() => chart?.setAis(ais), [chart, ais]);
  useEffect(() => chart?.loadWakes(), [chart, app.ships]);
  useEffect(() => chart?.onlyWakesOf(only), [chart, only]);
  useEffect(() => { if (layers.fixed.on) chart?.loadFixed(); }, [chart, layers.fixed.on, app.ships]);
  useEffect(() => chart?.setTool(tool, app.area), [chart, tool, app.area]);
  useEffect(() => { // a chosen ship is never hidden, for example after Undo: its image is shown
    const its = alone && !pointed && app.ships.features.find((f) => f.properties!.id === app.shipId)?.properties!.image;
    if (its && its !== app.imageId) app.show(its, app.shipId!);
  }, [alone, pointed, app.shipId]);
  useEffect(() => { if (alone && pointed) chart?.revealOutline(pointed); }, [chart, alone, pointed?.id]);
  useEffect(() => {
    if (image) chart?.showImage(image);
    const ship = ships.features.find((f) => f.properties!.id === app.shipId);
    if (ship) chart?.showShip(ship.geometry.coordinates as [number, number]); // opened from the gallery
  }, [chart, app.imageId]);
  useEffect(() => {
    const ship = ships.features.find((f) => f.properties!.id === app.shipId);
    if (ship) chart?.reveal(ship.geometry.coordinates as [number, number]);
  }, [app.shipId]);
  useEffect(() => {
    // The layer list hangs below the buttons, which may take two lines.
    const watcher = new ResizeObserver(() => host.current?.parentElement?.style.setProperty('--tools', `${tools.current?.offsetHeight ?? 40}px`));
    if (tools.current) watcher.observe(tools.current);
    return () => watcher.disconnect();
  }, []);

  const seen = ais.features.find((f) => aisKey(f.properties) === aisAt);
  const missed = app.ais.features.filter((f) => f.properties!.image === app.imageId && f.properties!.state === 'missed');
  /** Goes to the next AIS ship that was not detected (AIS-9). */
  const nextMissed = () => {
    const next = missed[(missed.findIndex((f) => aisKey(f.properties) === aisAt) + 1) % missed.length];
    if (!next) return;
    app.setShip(null);
    setLayers((l) => ({ ...l, ais: { ...l.ais, on: true } }));
    setAisAt(aisKey(next.properties));
    chart?.showShip(next.geometry.coordinates as [number, number]);
  };

  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6, 2e6].find((m) => m / place.metres > 60) ?? 5e6;
  const into = useGroupChoice();
  const listed = useMemo(() => lines(app.images, [...app.groups, null], app.folded), [app.images, app.groups, app.folded]);
  const start = async () => {
    const ids = [...app.ticked];
    if (await app.attempt(() => api.startJobs(ids, app.area, app.earlier, into.choice))) {
      app.say(t`${many(ids.length, 'image')} added to the queue.`);
      app.tick(ids, false);
      into.clear();
    }
  };
  const credit = [CREDIT, online && base !== 'plain' && BASE[base].credit, online && layers.seamarks.on && '© OpenSeaMap contributors'].filter(Boolean).join(' · ');
  const switchOutlines = () => {
    setOutlines(alone ? 'all' : 'one');
    setLayers((l) => ({ ...l, footprints: { ...l.footprints, on: true } }));
    if (!alone && !searching && image) chart?.revealImage(image);
  };
  const outlineSwitch = (
    <button className="outlines push" aria-label={t`Only the chosen image`} aria-pressed={alone} onClick={switchOutlines}
      title={alone ? t`The map shows only the chosen image and its ships. Press to show all` : t`The map shows the outlines and ships of all images. Press to show only the chosen one`}>
      <svg viewBox="0 0 24 24" aria-hidden="true">{!alone && <path d="M8 8V3h13v13h-5" />}<path d={alone ? 'M5 5h14v14H5z' : 'M3 8h13v13H3z'} /></svg>
    </button>
  );
  const free = app.images.filter(canStart).map((i) => i.id);
  const all = free.length > 0 && free.every((id) => app.ticked.has(id));

  return (
    <div className="map">
      <section className={`side${online ? ' tabbed' : ''}`}>
        {online && (
          <div className="row tabs">
            <button aria-pressed={!searching} onClick={() => app.setSearch({ open: false })}>{t`Library`}</button>
            <button aria-pressed={searching} onClick={() => app.setSearch({ open: true })}>{t`Search online`}{app.now.downloads.length ? ` (${app.now.downloads.length})` : ''}</button>
          </div>
        )}
        {searching ? <SearchPanel draw={() => { setTool('area'); app.say(HELP.area!); }} show={(area) => chart?.showArea(area)} extra={outlineSwitch} /> : <>
        <div className="row">
          {free.length > 0 && <input type="checkbox" aria-label={t`Choose all images that can start`} checked={all} onChange={() => app.tick(free, !all)} />}
          <h2>{t`Images`}</h2><span className="push" /><button onClick={app.add}>{t`Add`}</button>
        </div>
        <Pages items={listed} height={3.6} mark={app.imageId} at={listed.findIndex((l) => 'image' in l && l.image.id === app.imageId)} empty={t`No images yet. Press Add, or drop them in the window.`} extra={app.images.length > 1 && outlineSwitch}>
          {(line) => {
            if ('image' in line) return <Row key={line.image.id} image={line.image} inside={line.inside} />;
            const its = line.images.filter(canStart).map((i) => i.id);
            const every = its.length > 0 && its.every((id) => app.ticked.has(id));
            return (
              <GroupHead key={line.head?.id ?? ''} head={line.head} images={line.images}>
                <input type="checkbox" aria-label={t`Choose the images of ${line.head?.name ?? t`Not in a job`}`} checked={every} disabled={!its.length} onChange={() => app.tick(its, !every)} />
              </GroupHead>
            );
          }}
        </Pages>
        <div className="begin">
          {app.area && <div className="row"><span>{t`Only inside the drawn area`}</span><button className="plain" onClick={() => app.setArea(null)}>{t`Whole image`}</button></div>}
          {app.ticked.size > 0 && into.field}
          <button className="main" disabled={!app.ticked.size || into.unnamed} onClick={start}>
            {app.ticked.size ? t`Find ships in ${many(app.ticked.size, 'image')}` : t`Tick images to start`}
          </button>
        </div>
        </>}
      </section>
      <section className="stage">
        <div className="chart" ref={host} role="application" aria-label={t`Map. Arrow keys move, plus and minus zoom.`} />
        <div className="tools" ref={tools}>
          {([['move', t`Move`], ['area', t`Draw area`], ['ruler', t`Measure`], ['ship', t`Add ship`]] as const).map(([id, name]) => (
            <button key={id} aria-pressed={tool === id} onClick={() => { choose(id); if (HELP[id]) app.say(HELP[id]!); }}>{name}</button>
          ))}
          <button aria-pressed={layersOpen} onClick={() => { setLayersOpen(!layersOpen); setAdjusting(false); }}>{t`Layers`}</button>
          <button aria-pressed={adjusting} title={t`Brightness, contrast and colours of the chosen image`} onClick={() => { setAdjusting(!adjusting); setLayersOpen(false); }}>{t`Adjust`}</button>
          <button aria-pressed={auto === 'on'} title={t`Fits the image to the part in sight, again after each zoom or move`} onClick={() => setAuto(auto === 'on' ? 'off' : 'on')}>{t`Auto`}</button>
          <button aria-label={t`Zoom in`} title={t`Zoom in, with ]`} onClick={() => chart?.zoom(1)}>+</button>
          <button aria-label={t`Zoom out`} title={t`Zoom out, with [`} onClick={() => chart?.zoom(-1)}>−</button>
          {image && (
            <div className="looks">
              <div className="pair" role="group" aria-label={t`Under the image`}>
                <button aria-pressed={!photo} title={t`Shows the map under the image`} onClick={() => lookUnder('map')}>{t`Map`}</button>
                <button aria-pressed={photo} title={t`Shows the orthophoto under the image, or the online satellite map if there is none`} onClick={() => lookUnder('photo')}>{t`Orthophoto`}</button>
              </div>
              <label title={t`How much of the map or orthophoto shows through the image`}>{t`See through`}
                <input type="range" min="0" max="100" value={clear} aria-label={t`Transparency of the image`}
                  onChange={(e) => setLayers({ ...layers, picture: { on: true, strength: 1 - Number(e.target.value) / 100 } })} />
              </label>
              <button aria-pressed={app.marks} title={t`Shows or hides the marks on the ships, with H`} onClick={switchMarks}>{t`Marks`}</button>
              <button title={t`Shows the image from edge to edge`} onClick={() => chart?.showImage(image, tools.current?.offsetHeight, host.current?.parentElement?.querySelector<HTMLElement>('.card')?.offsetWidth)}>{t`Entire image`}</button>
              {chosen && <button title={t`Back to the ship`} onClick={() => chart?.showShip(chosen.geometry.coordinates as [number, number])}>{t`Ship`}</button>}
            </div>
          )}
        </div>
        <div className="foot">
          <span>{coordinates(place.lat, place.lng)}</span>
          <span>{distance(step)}<span className="scale" style={{ display: 'block', width: step / place.metres }} /></span>
          <span className="wide cut" title={credit}>{credit}</span>
        </div>
        {layersOpen ? (
          <div className="card top">
            {(Object.keys(START) as LayerName[]).filter((name) => (name !== 'orthophotos' || app.orthophotos.length > 0) && (name !== 'seamarks' || online) && (name !== 'ais' || app.aisLayers.length > 0) && (name !== 'hidden' || image?.hidden)).map((name) => (
              <div className="layer" key={name}>
                <label><input type="checkbox" checked={layers[name].on} onChange={(e) => setLayers({ ...layers, [name]: { ...layers[name], on: e.target.checked } })} />{LAYER_NAME[name]}</label>
                <input type="range" min={name === 'picture' ? 0 : 10} max="100" value={layers[name].strength * 100} aria-label={t`How solid: ${LAYER_NAME[name]}`} disabled={!layers[name].on}
                  onChange={(e) => setLayers({ ...layers, [name]: { ...layers[name], strength: Number(e.target.value) / 100 } })} />
              </div>
            ))}
            {online && (
              <select aria-label={t`Map background`} value={base} onChange={(e) => setBase(e.target.value as Base)}>
                {Object.entries(BASE).map(([id, { name }]) => <option key={id} value={id}>{name}</option>)}
              </select>
            )}
          </div>
        ) : adjusting ? (
          <div className="card top">
            {image && shown ? <>
              <select aria-label={t`Colours of the image`} value={shown} onChange={(e) => setView(e.target.value)}>
                {image.views.map((v) => <option key={v} value={v}>{VIEW[v]}</option>)}
              </select>
              {(['brightness', 'contrast', 'saturation'] as const).filter((name) => name !== 'saturation' || image.satellite !== 'S1').map((name) => (
                <label className="layer" key={name}>{sentence(word(name))}
                  <input type="range" min="-100" max="100" value={adjustment[name]} onChange={(e) => setAdjustment({ ...adjustment, [name]: Number(e.target.value) })} />
                </label>
              ))}
              <div className="row">
                <label><input type="checkbox" checked={auto === 'on'} onChange={(e) => setAuto(e.target.checked ? 'on' : 'off')} />{t`Auto, for the part in sight`}</label>
                <button className="push" disabled={adjustment === PLAIN} onClick={() => setAdjustment(PLAIN)}>{t`Reset`}</button>
              </div>
            </> : <span className="soft">{t`Choose an image in the list first.`}</span>}
          </div>
        ) : app.shipId ? <ShipCard id={app.shipId} redraw={() => { setCorrecting({ id: app.shipId!, after: correcting?.after ?? (tool === 'ship' ? 'ship' : 'move') }); setTool('ship'); app.say(REDRAW); }} /> : seen ? <AisCard ship={seen} more={missed.length} next={nextMissed} draw={() => { choose('ship'); app.say(HELP.ship!); }} /> : image ? <ImageCard image={image} missed={nextMissed} /> : null}
      </section>
    </div>
  );
}

const shipsOf = (ships: Ships, image: string | null): Ships => (image === null ? ships : { ...ships, features: ships.features.filter((f) => f.properties!.image === image) });

const CREDIT = 'Copernicus Sentinel · USGS Landsat · ESA WorldCover · Natural Earth · Satlas';
type Base = 'plain' | 'satellite' | 'streets';
const BASE: Record<Base, { name: string; credit: string }> = {
  plain: { name: t`Plain map (offline)`, credit: '' },
  satellite: { name: t`Satellite map (online)`, credit: 'Sentinel-2 cloudless by EOX (Copernicus data 2020)' },
  streets: { name: t`Street map (online)`, credit: '© OpenStreetMap contributors' },
};
const canStart = (image: Image) => image.state === 'new' || image.state === 'reviewed' || image.state === 'needs_review' || image.state === 'stopped' || image.state === 'failed';

function Row({ image, inside }: { image: Image; inside: boolean }) {
  const app = useApp();
  const job = app.jobOf(image.id);
  return (
    <div className={`item${inside ? ' inside' : ''}`} data-state={image.state} aria-selected={image.id === app.imageId}>
      <input type="checkbox" aria-label={t`Choose ${imageName(image)}`} checked={app.ticked.has(image.id)} disabled={!canStart(image)}
        onChange={(e) => app.tick([image.id], e.target.checked)} />
      <button className="name" title={image.name} onClick={() => app.show(image.id)}>
        <div className="cut">{SATELLITE[image.satellite]}</div>
        <span className="soft cut">{time(image.time_utc)}</span>
        <Bar job={job} />
      </button>
      <span className="state">{stateText(image, job)}</span>
    </div>
  );
}

function ImageCard({ image, missed }: { image: Image; missed: () => void }) {
  const app = useApp();
  const job = app.jobOf(image.id);
  const earlier = app.images.find((i) => i.id === (job ? job.earlier_image_id : image.earlier_image_id));
  const active = !!job && ['running', 'queued', 'paused'].includes(job.state);
  const older = app.images.filter((i) => i.satellite === 'S1' && i.orbit_direction === image.orbit_direction && i.time_utc < image.time_utc);
  const locked = app.now.locked_shapefiles.includes(image.name);
  const remove = () => app.confirm({
    title: t`Remove this image?`,
    about: t`This takes the image off the list with its ships and shapefile. ${image.in_library ? t`The copy in the library is deleted. The file you added it from stays.` : t`The original file stays.`}`,
    yes: t`Remove`,
    step: () => api.removeImage(image.id),
  });
  return (
    <div className="card">
      <h3>{imageName(image)}</h3>
      <span className="soft">{note(image, job)}</span>
      <GroupOf image={image} />
      {!active && <span className="soft wide">{WORKFLOW[image.satellite]}</span>}
      {image.satellite === 'S1' && (
        <span className="soft">{earlier ? t`Compared with the image of ${earlier.time_utc.slice(0, 10)}` : t`No earlier image in the library, so platforms may be reported as ships`}</span>
      )}
      {image.satellite === 'S1' && !active && older.length > 0 && (
        <label className="soft">{t`For the next run`}
          <select aria-label={t`Earlier image`} value={app.earlier[image.id] ?? image.earlier_image_id ?? ''} onChange={(e) => app.setEarlier(image.id, e.target.value)}>
            {!image.earlier_image_id && !app.earlier[image.id] && <option value="">{t`no earlier image`}</option>}
            {older.map((i) => <option key={i.id} value={i.id}>{t`compare with ${time(i.time_utc)}`}</option>)}
          </select>
        </label>
      )}
      {image.hidden && image.hidden.share >= 0.005 && <span className="soft">{t`Clouds hide ${Math.round(image.hidden.share * 100)}% of this image. Ships there cannot be seen.`}</span>}
      {image.ais_missed > 0 && <span className="row"><span className="soft">{t`${many(image.ais_missed, 'AIS ship')} not detected`}</span><button onClick={missed}>{t`Show`}</button></span>}
      {locked && <strong>{t`The shapefile is open in another program. Close it there, and your changes are saved.`}</strong>}
      {image.shapefile && <span className="soft cut" title={image.shapefile}>{t`Shapefile: ${image.shapefile}`}</span>}
      {image.cutoff !== null && <CutOff key={image.id} image={image} />}
      {!image.views.length && <span className="soft">{t`The picture for the map is being made.`}</span>}
      <div className="row wrap"><JobButtons image={image} />
        {job?.details && <button onClick={() => app.confirm({ title: t`Details of the failure`, about: job.details!, yes: t`Copy`, step: () => navigator.clipboard.writeText(job.details!) })}>{t`Details`}</button>}
        <button className="bad" disabled={active} onClick={remove}>{t`Remove image`}</button></div>
    </div>
  );
}

/** Shows more doubtful ships, or fewer, without a new run (DET-7). */
function CutOff({ image }: { image: Image }) {
  const app = useApp();
  const [value, setValue] = useState(image.cutoff!);
  const save = () => { if (value !== image.cutoff) void app.attempt(() => api.setCutoff(image.id, value)); };
  return (
    <label className="soft">{t`Lowest score ${Math.round(value * 100)}%`}
      <input type="range" min="0.05" max="0.95" step="0.05" value={value} aria-label={t`Lowest score`}
        onChange={(e) => setValue(Number(e.target.value))} onPointerUp={save} onKeyUp={save} onBlur={save} />
    </label>
  );
}

/** A ship that is known from AIS. */
function AisCard({ ship, more, next, draw }: { ship: GeoJSON.Feature<GeoJSON.Point>; more: number; next: () => void; draw: () => void }) {
  const p = ship.properties!;
  const [lon, lat] = ship.geometry.coordinates as [number, number];
  return (
    <div className="card">
      <h3>{t`AIS ship ${p.mmsi}`}</h3>
      <dl>
        {p.length !== null && <><dt>{t`Length`}</dt><dd>{metres(p.length)}</dd></>}
        {p.speed !== null && <><dt>{t`Speed`}</dt><dd>{t`${p.speed.toFixed(1)} knots`}{p.course !== null && p.speed >= 1 ? t`, towards ${Math.round(p.course)}°` : ''}</dd></>}
        <dt>{t`Place`}</dt><dd>{coordinates(lat, lon)}</dd>
      </dl>
      <span className="soft">{sentence(AIS_SHIP[p.state] ?? p.state)}{p.why ? `: ${FALSE[p.why] ?? p.why}` : ''}</span>
      {p.state === 'missed' && <div className="row wrap"><button className="main" onClick={draw}>{t`Draw the ship`}</button>{more > 1 && <button className="push" onClick={next}>{t`Next one`}</button>}</div>}
    </div>
  );
}
const sentence = (words: string) => words[0]!.toUpperCase() + words.slice(1);

/** Which AIS ship a detection is, and the operator's own choice (AIS-11). */
function AisMatch({ ship }: { ship: Ship }) {
  const app = useApp();
  const [near, setNear] = useState<Awaited<ReturnType<typeof api.aisNear>>>([]);
  useEffect(() => { let here = true; api.aisNear(ship.id).then((n) => here && setNear(n), () => {}); return () => { here = false; }; }, [ship.id, app.ais]);
  const chosen = ship.ais_by_operator ? ship.mmsi ?? 'none' : 'automatic';
  const known = near.some((n) => n.mmsi === ship.mmsi);
  return (
    <select aria-label={t`AIS ship`} value={chosen} title={ship.ais_distance_m !== null ? t`${Math.round(ship.ais_distance_m)} m from its AIS position` : undefined}
      onChange={(e) => app.attempt(() => api.chooseAis(ship.id, e.target.value === 'automatic' ? { automatic: true } : { automatic: false, mmsi: e.target.value === 'none' ? null : e.target.value }))}>
      <option value="automatic">{ship.ais_by_operator ? t`Let the app choose` : ship.mmsi ?? sentence(AIS[ship.ais_status!])}</option>
      <option value="none">{t`None of the AIS ships`}</option>
      {ship.ais_by_operator && ship.mmsi && !known && <option value={ship.mmsi}>{ship.mmsi}</option>}
      {near.map((n) => <option key={n.mmsi} value={n.mmsi}>{t`${n.mmsi}, ${n.distance_m.toFixed(0)} m away`}{n.length_m ? t`, ${Math.round(n.length_m)} m long` : ''}</option>)}
    </select>
  );
}

function ShipCard({ id, redraw }: { id: string; redraw: () => void }) {
  const app = useApp();
  const [ship, setShip] = useState<Ship | null>(null);
  useEffect(() => {
    let here = true;
    api.ship(id).then((s) => here && setShip(s), () => here && app.setShip(null));
    return () => { here = false; };
  }, [id, app.ships]);
  const waiting = useMemo(() => app.ships.features.filter((s) => s.properties!.review === 'unreviewed' && !s.properties!.removed), [app.ships]);
  const decide = (review: Ship['review']) => app.decide([id], review);
  const following = () => { if (waiting.length) { const f = next(waiting, id); app.show(f.properties!.image, f.properties!.id); } };
  useKeys({ a: () => decide('accepted'), d: () => decide('declined'), u: app.undo, n: following });
  if (!ship || ship.id !== id) return null;
  const isFixed = ship.filter_reason === 'fixed_object';
  const setFixed = (fixed: boolean) => app.attempt(async () => {
    setShip(await api.setFixed(id, fixed));
    app.say(fixed ? t`Marked. Detections at this place are left out in every image.` : t`Taken off the map of fixed objects.`);
  });
  const removed = ship.filter_reason && ship.review === 'unreviewed';
  return (
    <div className="card">
      <dl>
        <dt>{t`Confidence`}</dt><dd title={t`Of 100 ships like this in the test images, so many were real. The lowest score of an image is about the score.`}>{ship.score === null ? t`drawn by hand` : t`${percent(ship.confidence ?? ship.score)}, score ${percent(ship.score)}`}</dd>
        {ship.length_m !== null && <><dt>{t`Length`}</dt><dd>{metres(ship.length_m)}</dd></>}
        {ship.width_m !== null && ship.source === 'auto' && <><dt>{t`Width`}</dt><dd>{metres(ship.width_m)}</dd></>}
        {ship.ship_type && <><dt>{t`Type`}</dt><dd>{TYPE[ship.ship_type] ?? word(ship.ship_type)}</dd></>}
        <dt>{t`Motion`}</dt><dd title={BASIS[ship.motion_by]}><select aria-label={t`Motion`} value={ship.motion} onChange={(e) => void app.correct([id], e.target.value as Ship['motion'])}>
          <option value="moving">{t`moving`}</option>
          <option value="standing">{t`standing`}</option>
        </select></dd>
        {ship.motion === 'moving' && <><dt>{t`Speed`}</dt><dd>{ship.speed_kn ? t`about ${ship.speed_kn.toFixed(0)} knots` : t`not known`}</dd></>}
        {ship.heading_deg !== null && <><dt>{t`Heading`}</dt><dd>{ship.heading_deg.toFixed(0)}°{ship.motion === 'standing' && ship.source === 'auto' ? t` or opposite` : ''}</dd></>}
        {ship.ais_status && <><dt>{t`AIS`}</dt><dd><AisMatch ship={ship} /></dd></>}
        <dt>{t`Place`}</dt><dd>{coordinates(ship.lat, ship.lon)}</dd>
        <dt>{t`Zone`}</dt><dd>{word(ship.zone)}</dd>
        {ship.flags.length > 0 && <><dt>{t`Note`}</dt><dd>{ship.flags.map((f) => FLAG[f] ?? f).join(', ')}</dd></>}
        <dt>{t`Review`}</dt><dd>{removed ? t`removed` : REVIEW[ship.review]}</dd>
      </dl>
      {removed && <span className="soft">{t`${REMOVED[ship.filter_reason!] ?? ship.filter_reason!}. Put it back if it is a ship.`}</span>}
      <input key={ship.id} aria-label={t`Note`} placeholder={t`Note`} maxLength={1000} defaultValue={ship.note ?? ''}
        onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }}
        onBlur={(e) => { const note = e.target.value; if (note !== (ship.note ?? '')) void app.attempt(() => api.changeShip(id, { note })); }} />
      <div className="row wrap">
        <button className="main" disabled={ship.review === 'accepted'} onClick={() => decide('accepted')}>{removed ? t`Put back` : t`Accept`}</button>
        <button disabled={ship.review === 'declined'} onClick={() => decide('declined')}>{t`Decline`}</button>
        {ship.source === 'auto' && ship.filter_reason !== 'land' && (
          <button title={isFixed ? t`Ships here are reported again, in every image` : t`A platform, turbine, rock or buoy. Detections here are left out, in every image`} onClick={() => setFixed(!isFixed)}>
            {isFixed ? t`No fixed object here` : t`Fixed object`}
          </button>
        )}
        <button title={t`Draw it again, to correct its place, length and heading`} onClick={redraw}>{t`Redraw`}</button>
        <button title={t`Back to the review, with M`} onClick={() => app.go('gallery')}>{t`Gallery`}</button>
        <button className="push" disabled={!waiting.length} onClick={following}>{t`Next ship`}</button>
      </div>
    </div>
  );
}

function next(waiting: GeoJSON.Feature[], id: string): GeoJSON.Feature {
  const here = waiting.findIndex((s) => s.properties!.id === id);
  return waiting[(here + 1) % waiting.length]!;
}
