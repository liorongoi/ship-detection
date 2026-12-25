// Finds images online for an area and dates, and downloads the chosen ones (SRC-2 to SRC-10).
import { useEffect, useState, type ReactNode } from 'react';
import { api, type FoundImage, type Polygon } from './api';
import { Pages } from './pages';
import { useApp } from './state';
import { many, SATELLITE, time } from './text';

const MOST = 250; // for each satellite, as in the service
const DOWNLOADS_SHOWN = 2;

export function SearchPanel({ draw, show, extra }: { draw: () => void; show: (area: Polygon) => void; extra: ReactNode }) {
  const app = useApp();
  const { search, setSearch } = app;
  const { found, ticked } = search;
  const [sizes, setSizes] = useState<Record<string, number>>({});
  const chosen = [...ticked].sort().join();
  useEffect(() => { // the providers tell the size only when they are asked for one image (SRC-6)
    for (const id of ticked) if (!(id in sizes)) api.downloadSize(id).then((mb) => setSizes((old) => ({ ...old, [id]: mb })), () => {});
  }, [chosen]);
  const known = [...ticked].every((id) => id in sizes) && size([...ticked].reduce((sum, id) => sum + sizes[id]!, 0));
  const waiting = new Set(app.now.downloads.map((d) => d.id));

  const load = () => app.attempt(async () => {
    const [path] = await api.choose('area');
    if (!path) return;
    const { area, parts, exact } = await api.loadArea(path);
    app.setArea(area as unknown as Polygon);
    show(area as unknown as Polygon);
    if (!exact) app.say(parts > 1 ? `The file has ${parts} areas. The search uses one outline around all of them.` : 'The outline in the file was simplified for the search.');
  });
  const ask = async () => {
    setSearch({ busy: true });
    await app.attempt(async () => {
      const found = await api.search({ area: app.area!, start: search.start, end: search.end, satellites: search.satellites, most_cloud: search.cloud });
      setSearch({ found, ticked: new Set(), pointed: null });
      show(app.area!);
      if (found.filter((f) => f.satellite === 'S1').length >= MOST || found.filter((f) => f.satellite === 'S2').length >= MOST)
        app.say('There are more images than the list can hold. It shows the newest. Choose fewer days to see the others.');
    });
    setSearch({ busy: false });
  };
  const tick = (id: string) => {
    const next = new Set(ticked);
    if (!next.delete(id)) next.add(id);
    setSearch({ ticked: next, pointed: id });
  };
  const fetchThem = async () => {
    const ids = [...ticked];
    const started = await app.attempt(async () => {
      await api.download(ids);
      // The older radar image of the same place helps to tell platforms from ships (SRC-10).
      const missing = [];
      for (const id of ids.filter((i) => i.startsWith('S1'))) {
        const older = await api.earlier(id).catch(() => null);
        if (older) missing.push(older.id);
      }
      if (missing.length) await api.download(missing);
    });
    if (started) setSearch({ ticked: new Set() });
  };
  const satellite = (name: 'S1' | 'S2') => (
    <label><input type="checkbox" checked={search.satellites.includes(name)}
      onChange={(e) => setSearch({ satellites: e.target.checked ? [...search.satellites, name] : search.satellites.filter((s) => s !== name) })} />{SATELLITE[name]}</label>
  );
  const problem = !app.area ? 'Draw or load an area first' : !search.satellites.length ? 'Choose a satellite' : !search.start || !search.end ? 'Choose the dates' : '';

  return (
    <div className="search">
      <div className="ask-for">
        <div className="row"><button onClick={draw}>{app.area ? 'Draw another area' : 'Draw the area'}</button><button onClick={load}>From a file</button></div>
        <div className="row">
          <input type="date" aria-label="First date" value={search.start} max={search.end} onChange={(e) => setSearch({ start: e.target.value })} />
          <input type="date" aria-label="Last date" value={search.end} min={search.start} onChange={(e) => setSearch({ end: e.target.value })} />
        </div>
        <div className="row">{satellite('S1')}{satellite('S2')}</div>
        {search.satellites.includes('S2') && (
          <label className="soft">Cloud up to {search.cloud}%
            <input type="range" min="0" max="100" step="5" value={search.cloud} aria-label="Most cloud" onChange={(e) => setSearch({ cloud: Number(e.target.value) })} /></label>
        )}
        <button className={ticked.size ? '' : 'main'} disabled={!!problem || search.busy} onClick={ask}>{search.busy ? 'Searching…' : problem || 'Search'}</button>
      </div>
      <Pages items={found ?? []} height={3.1} at={found?.findIndex((f) => f.id === search.pointed)}
        empty={found ? 'Nothing was found. Try more days, or allow more cloud.' : 'Found images appear here and on the map.'} extra={found && found.length > 1 && extra}>
        {(f) => (
          <div className="item" key={f.id} aria-selected={f.id === search.pointed}>
            <input type="checkbox" aria-label={`Choose ${SATELLITE[f.satellite]} of ${time(f.time_utc)}`} checked={ticked.has(f.id)} disabled={f.in_library || waiting.has(f.id)} onChange={() => tick(f.id)} />
            <button className="name" title={f.id} onClick={() => setSearch({ pointed: f.id })}>
              <div className="cut">{SATELLITE[f.satellite]}</div><span className="soft cut">{time(f.time_utc)}</span>
            </button>
            <span className="state two">{about(f, waiting)}</span>
          </div>
        )}
      </Pages>
      <button className="main" disabled={!ticked.size} onClick={fetchThem}>{ticked.size ? `Download ${many(ticked.size, 'image')}${known ? `, ${known}` : ''}` : 'Tick images to download'}</button>
      <div className="ask-for">
        {app.now.downloads.slice(0, DOWNLOADS_SHOWN).map((d) => (
          <div className="item" key={d.id}>
            <span />
            <div className="name" title={d.error ?? d.name}>
              <div className="cut">{SATELLITE[d.id.slice(0, 2) as 'S1']} {taken(d.id)}</div>
              {d.state === 'failed' ? <span className="soft two-lines">{d.error}</span> : <div className="bar"><i style={{ width: `${d.progress * 100}%` }} /></div>}
            </div>
            <span className="state">
              {d.state === 'running' ? `${Math.floor(d.progress * 100)}%${d.megabytes ? ` of ${size(d.megabytes)}` : ''}` : d.state === 'queued' ? 'waiting' : <button onClick={() => app.attempt(() => api.download([d.id]))}>Try again</button>}
              <button className="plain" aria-label={`Stop the download of ${taken(d.id)}`} title="Take it off the list" onClick={() => app.attempt(() => api.removeDownload(d.id))}>✕</button>
            </span>
          </div>
        ))}
        {app.now.downloads.length > DOWNLOADS_SHOWN && <span className="soft">and {app.now.downloads.length - DOWNLOADS_SHOWN} more downloads</span>}
      </div>
    </div>
  );
}

const about = (f: FoundImage, waiting: Set<string>) =>
  f.in_library ? 'in the library' : waiting.has(f.id) ? 'downloading' : <>{Math.round(f.covered * 100)}% of area{f.cloud !== null && <><br />{Math.round(f.cloud)}% cloud</>}</>;
const size = (megabytes: number) => (megabytes < 1000 ? `${Math.round(megabytes)} MB` : `${(megabytes / 1000).toFixed(1)} GB`);
/** The day in the name of a product. */
const taken = (id: string) => id.replace(/^.*?_(\d{4})(\d\d)(\d\d)T.*$/, '$1-$2-$3');
