// The catalog: what the operator's image folders hold, and where imported images are saved.
import { useEffect, useMemo, useState } from 'react';
import { api, CHOOSING, type CatalogEntry, type CatalogFolder, type CatalogSearch, type ImportResult, type Polygon } from './api';
import { Dialog } from './dialog';
import { AreaMap } from './area-map';
import { Icon } from './icon';
import { Pages } from './pages';
import { useApp, useKept } from './state';
import { SATELLITE, time } from './text';
import { leftToRight, many, t } from './language';

const FOLDER = 'M3 6h6l2 2h10v11H3z';
const NOTHING: CatalogSearch = { show: 'images', words: '', satellites: [], start: null, end: null, area: null, most_cloud: 100 };
const SHOW: Record<NonNullable<CatalogSearch['show']>, string> = { images: t`Satellite images`, others: t`Other pictures and movies`, unusable: t`Cannot be read` };
const KINDS: Record<string, { name: string; satellites: CatalogEntry['satellite'][] }> = {
  all: { name: t`All satellites`, satellites: [] }, S1: { name: SATELLITE.S1, satellites: ['S1'] }, S2: { name: SATELLITE.S2, satellites: ['S2'] },
  L: { name: t`Landsat 8 and 9`, satellites: ['L8', 'L9'] },
};
// Kept while other screens are open.
let last = NOTHING;

export function CatalogScreen({ dark }: { dark: boolean }) {
  const app = useApp();
  const [folders, setFolders] = useState<CatalogFolder[] | null>(null);
  const [wanted, setWanted] = useState(last);
  const [found, setFound] = useState<{ total: number; entries: CatalogEntry[] } | null>(null);
  const [ticked, setTicked] = useState(new Set<string>());
  const [pointed, point] = useState<string | null>(null);
  const [outlines, setOutlines] = useKept<'all' | 'one'>('catalog-outlines', 'all');
  const [managing, manage] = useState(false);
  const [busy, setBusy] = useState(false);
  const change = (part: Partial<CatalogSearch>) => { last = { ...wanted, ...part }; setWanted(last); setTicked(new Set()); };

  useEffect(() => { void app.attempt(async () => setFolders(await api.catalogFolders())); }, [app.now.catalog]);
  // Only what changes the list, and not each step of the reading.
  const state = JSON.stringify(folders?.map((f) => [f.id, f.home, f.images, f.others, f.unusable, f.looked_utc]));
  useEffect(() => { // after a short rest, so that not every letter asks
    let late = false;
    const timer = setTimeout(() => app.attempt(async () => {
      const answer = await api.searchCatalog(wanted);
      if (late) return;
      setFound(answer);
      const there = new Set(answer.entries.map((e) => e.id));
      setTicked((old) => ([...old].every((id) => there.has(id)) ? old : new Set([...old].filter((id) => there.has(id)))));
    }), 250);
    return () => { late = true; clearTimeout(timer); };
  }, [wanted, state, app.images]);

  const entries = found?.entries ?? [];
  const images = useMemo(() => entries.flatMap((e) => (e.footprint ? [{ id: e.id, footprint: e.footprint }] : [])), [found]);
  // Until an image is chosen, all outlines stay, so that the map is not empty.
  const chosen = outlines === 'one' && images.find((i) => i.id === pointed);
  const shown = useMemo(() => (chosen ? [chosen] : images), [chosen, images]);
  const free = entries.filter(canAdd).map((e) => e.id);
  const all = free.length > 0 && free.every((id) => ticked.has(id));
  const tick = (id: string) => { const next = new Set(ticked); if (!next.delete(id)) next.add(id); setTicked(next); point(id); };
  const add = async () => {
    setBusy(true);
    await app.attempt(async () => {
      const ids = [...ticked];
      const answers: ImportResult[] = [];
      while (ids.length) answers.push(...(await api.importFromCatalog(ids.splice(0, 100))));
      const added = answers.flatMap((a) => (a.image ? [a.image.id] : []));
      const problem = answers.find((a) => a.problem)?.problem;
      setTicked(new Set());
      app.tick(added, true);
      if (problem) app.say(problem);
      if (added.length) app.show(added[0]!);
    });
    setBusy(false);
  };

  if (folders && !folders.length) return <Start />;
  const looking = folders?.find((f) => f.looking && f.total > 0);
  const problem = folders?.find((f) => f.problem);
  const kind = Object.keys(KINDS).find((k) => String(KINDS[k]!.satellites) === String(wanted.satellites)) ?? 'all';
  const pictures = wanted.show === 'images';
  const every = outlines === 'all';
  const footprints = (
    <button className="outlines push" aria-label={t`All footprints`} aria-pressed={every} onClick={() => setOutlines(every ? 'one' : 'all')}
      title={every ? t`The map shows all footprints. Press to show only the chosen image` : t`The map shows only the chosen image. Press to show all footprints`}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 8V3h13v13h-5M3 8h13v13H3z" /></svg>
    </button>
  );
  return (
    <div className="map catalog">
      <section className="side">
        <div className="row"><h2>{t`Catalog`}</h2><span className="push" /><button onClick={() => manage(true)}>{t`Folders`}{problem && <b className="wrong"> !</b>}</button></div>
        <div className="ask-for">
          <input type="search" aria-label={t`Search by name or folder`} placeholder={t`Search by name or folder`} maxLength={200} value={wanted.words} onChange={(e) => change({ words: e.target.value })} />
          <div className="row">
            <select aria-label={t`Show`} value={wanted.show} onChange={(e) => change({ show: e.target.value as CatalogSearch['show'], ...(e.target.value !== 'images' && { satellites: [], start: null, end: null, most_cloud: 100 }) })}>
              {Object.entries(SHOW).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
            {pictures && <select aria-label={t`Satellite`} value={kind} onChange={(e) => change({ satellites: KINDS[e.target.value]!.satellites as CatalogSearch['satellites'] })}>
              {Object.entries(KINDS).map(([id, { name }]) => <option key={id} value={id}>{name}</option>)}
            </select>}
          </div>
          {pictures && <div className="row">
            <input type="date" aria-label={t`First date`} value={wanted.start ?? ''} max={wanted.end ?? undefined} onChange={(e) => change({ start: e.target.value || null })} />
            <input type="date" aria-label={t`Last date`} value={wanted.end ?? ''} min={wanted.start ?? undefined} onChange={(e) => change({ end: e.target.value || null })} />
          </div>}
          {pictures && kind !== 'S1' && <label className="soft">{t`Cloud up to ${wanted.most_cloud ?? 100}%`}
            <input type="range" min="0" max="100" step="5" value={wanted.most_cloud} aria-label={t`Most cloud`} onChange={(e) => change({ most_cloud: Number(e.target.value) })} /></label>}
        </div>
        <div className="row tally-line">
          {free.length > 0 && <input type="checkbox" aria-label={t`Choose all listed images`} checked={all} onChange={() => setTicked(new Set(all ? [] : free))} />}
          <span className="soft cut" role="status">{looking ? t`Reading ${looking.done} of ${looking.total} new files` : found ? (found.total > entries.length ? t`The newest ${entries.length} of ${found.total}` : many(found.total, pictures ? 'image' : 'file')) : ''}</span>
          {JSON.stringify(wanted) !== JSON.stringify(NOTHING) && <button className="plain push" onClick={() => change(NOTHING)}>{t`Show all`}</button>}
        </div>
        <Pages items={entries} height={3.6} mark={pointed} at={entries.findIndex((e) => e.id === pointed)} empty={found ? t`Nothing in the catalog fits.` : ''} extra={footprints}>
          {(e) => (
            <div className="item" key={e.id} aria-selected={e.id === pointed}>
              {pictures ? <input type="checkbox" aria-label={t`Choose ${e.name}`} checked={ticked.has(e.id)} disabled={!canAdd(e)} onChange={() => tick(e.id)} /> : <span />}
              <button className="name" title={e.problem ?? e.path} onClick={() => point(e.id)}>
                <div className="cut">{e.satellite && e.time_utc ? `${SATELLITE[e.satellite]}, ${time(e.time_utc)}` : leftToRight(e.name)}</div>
                <span className="soft cut">{e.problem ?? leftToRight(e.satellite ? e.name : e.path)}</span>
              </button>
              <span className="state two">{about(e)}</span>
            </div>
          )}
        </Pages>
        <button className="main" disabled={!ticked.size || busy} onClick={add}>{busy ? t`Checking the images.` : ticked.size ? t`Add ${many(ticked.size, 'image')} to the library` : t`Tick images to add them to the library`}</button>
      </section>
      <AreaMap key={String(dark)} area={wanted.area as Polygon | null} set={(area) => change({ area })} optional dark={dark} outlines={{ images: shown, ticked, pointed, point }} />
      {managing && folders && <Dialog close={() => manage(false)}><Folders folders={folders} close={() => manage(false)} /></Dialog>}
    </div>
  );
}

const canAdd = (e: CatalogEntry) => e.kind === 'product' && !e.problem && !e.in_library;
const size = (megabytes: number) => (megabytes < 1000 ? t`${Math.round(megabytes)} MB` : t`${(megabytes / 1000).toFixed(1)} GB`);
const about = (e: CatalogEntry) => (
  <>{e.in_library ? t`in the library` : e.covered !== null ? t`${Math.round(e.covered * 100)}% of area` : size(e.megabytes)}{e.cloud !== null && <><br />{t`${Math.round(e.cloud)}% cloud`}</>}</>
);

/** Asks for a folder in the window of the system, and adds it. */
function useNewFolder() {
  const app = useApp();
  const [busy, setBusy] = useState(false);
  const add = async (home: boolean) => {
    setBusy(true);
    await app.attempt(async () => {
      const [path] = await api.choose('folder');
      if (path) await api.addCatalogFolder(path, home);
    });
    setBusy(false);
  };
  // On a server the folders are for its administrators.
  return { add, busy, decides: app.status?.me?.administrator ?? true };
}

/** Before there is a folder. */
function Start() {
  const { add, busy, decides } = useNewFolder();
  return (
    <section className="results start">
      <div>
        <h2>{t`Build your image catalog`}</h2>
        <p>{t`Choose the folder that holds your images. The app reads the satellite, time, place and cloud of each one, and keeps the list up to date.`}</p>
      </div>
      <div className="modes three">
        <div><Icon path={FOLDER} /><b>{t`Your files stay`}</b><span>{t`Images in the folder are read where they are, and never changed`}</span></div>
        <div><Icon path="M12 3v11M8 10l4 4 4-4M4 15v5h16v-5" /><b>{t`Imports are saved`}</b><span>{t`Every image you import is copied into this folder and listed`}</span></div>
        <div><Icon path="M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12M14.5 14.500L20 20" /><b>{t`Find any image`}</b><span>{t`By area, date, satellite, cloud or name`}</span></div>
      </div>
      {decides ? <button className="main" disabled={busy} onClick={() => add(true)}>{busy ? CHOOSING : t`Choose the catalog folder`}</button> : <b>{t`An administrator chooses the folder.`}</b>}
    </section>
  );
}

/** The folders of the catalog, and the one where imported images are saved. */
function Folders({ folders, close }: { folders: CatalogFolder[]; close: () => void }) {
  const app = useApp();
  const { add, busy, decides } = useNewFolder();
  const [removing, remove] = useState<string | null>(null);
  return (
    <div className="ask folders">
      <h2>{t`Folders of the catalog`}</h2>
      <p className="soft">{t`The app looks for new images in them every 5 minutes. Imported images are saved in the marked folder.`}</p>
      <div className="answers"><Pages items={folders} height={5.4} empty="">
        {(f) => (
          <div className="item" key={f.id}>
            <input type="radio" name="home" aria-label={t`Save imported images in ${f.path}`} checked={f.home} disabled={!decides} onChange={() => app.attempt(() => api.setCatalogHome(f.id))} />
            <div className="name">
              <div className="cut" title={f.path}>{leftToRight(f.path)}</div>
              <span className={`cut ${f.problem ? 'wrong' : 'soft'}`} title={f.problem ?? undefined}>{f.problem ?? (f.looking ? (f.total ? t`Reading ${f.done} of ${f.total} new files` : t`Looking for new images now…`) : f.looked_utc ? t`Last look ${time(f.looked_utc)} UTC.` : '')}</span>
              <span className="soft cut">{[f.home && t`Imports are saved here`, many(f.images, 'image'), f.others > 0 && t`${f.others} other files`, f.unusable > 0 && t`${f.unusable} cannot be read`].filter(Boolean).join(' · ')}</span>
            </div>
            <div className="row">
              {removing === f.id ? <>
                <button onClick={() => remove(null)}>{t`Cancel`}</button>
                <button className="bad" title={t`The files stay in the folder`} onClick={() => { remove(null); void app.attempt(() => api.removeCatalogFolder(f.id)); }}>{t`Take it out`}</button>
              </> : <>
                <button disabled={f.looking} onClick={() => app.attempt(() => api.lookAtCatalogFolder(f.id))}>{t`Check now`}</button>
                {decides && <button className="plain" aria-label={t`Take ${f.path} out of the catalog`} title={t`Take it out of the catalog. The files stay`} onClick={() => remove(f.id)}>✕</button>}
              </>}
            </div>
          </div>
        )}
      </Pages></div>
      <div className="row">{decides && <button disabled={busy} onClick={() => add(!folders.some((f) => f.home))}>{busy ? CHOOSING : t`Add a folder`}</button>}<span className="push" /><button className="main" onClick={close}>{t`Close`}</button></div>
    </div>
  );
}
