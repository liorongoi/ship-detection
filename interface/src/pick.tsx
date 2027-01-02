// Choosing files on a shared server, where no window of the system can open: its folders, or an upload.
import { useEffect, useRef, useState } from 'react';
import { api, picker, type Kind, type ServerEntry, type ServerFolder } from './api';
import { Dialog } from './dialog';
import { Pages } from './pages';
import { leftToRight, t } from './language';

/** What may be chosen, and whether a file may also come from the computer of the person. */
const WHAT: Partial<Record<Kind, { title: string; ends?: string; folder?: boolean; upload?: boolean }>> = {
  files: { title: t`Choose images on the server`, ends: '.zip .tar .tar.gz .tgz .safe', folder: true },
  folder: { title: t`Choose a folder on the server`, folder: true },
  heights: { title: t`Choose the folder with the height files`, folder: true },
  orthophoto: { title: t`Add an orthophoto`, ends: '.tif .tiff .mbtiles', upload: true },
  area: { title: t`Load an area`, ends: '.shp .gpkg .geojson .json .kml', upload: true },
  ais: { title: t`Add AIS`, ends: '.csv .txt .shp .gpkg .geojson .json', upload: true },
  backup: { title: t`Restore`, ends: '.plusbackup .shipbackup', upload: true },
};
const fits = (entry: ServerEntry, ends = '') => entry.folder || ends.split(' ').some((end) => end && entry.name.toLowerCase().endsWith(end));
const size = (bytes: number) => (bytes < 1e6 ? `${Math.ceil(bytes / 1e3)} kB` : bytes < 1e9 ? `${Math.round(bytes / 1e6)} MB` : `${(bytes / 1e9).toFixed(1)} GB`);

export function Picker() {
  const [asked, setAsked] = useState<{ kind: Kind; answer: (paths: string[]) => void } | null>(null);
  useEffect(() => {
    picker.open = (kind) => new Promise((answer) => setAsked({ kind, answer }));
    return () => { picker.open = null; };
  }, []);
  if (!asked) return null;
  return <Choose key={asked.kind} kind={asked.kind} done={(paths) => { asked.answer(paths); setAsked(null); }} />;
}

function Choose({ kind, done }: { kind: Kind; done: (paths: string[]) => void }) {
  const what = WHAT[kind]!;
  const [place, setPlace] = useState<ServerFolder | null>(null);
  const [ticked, setTicked] = useState(new Set<string>());
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const several = kind === 'files';

  const go = async (path: string | null) => {
    setProblem('');
    try {
      let found = await api.serverFiles(path);
      const [only] = found.entries;
      if (path === null && only && found.entries.length === 1) found = { ...await api.serverFiles(only.path), parent: null };
      setPlace(found);
      setTicked(new Set());
    } catch (error) { setProblem((error as Error).message); }
  };
  useEffect(() => { void go(null); }, []);
  const upload = async (given: File | undefined) => {
    if (!given) return;
    setBusy(true);
    setProblem('');
    try { done([await api.upload(given)]); } catch (error) { setProblem((error as Error).message); setBusy(false); }
  };

  const entries = place?.entries.filter((entry) => fits(entry, what.ends)) ?? [];
  const tick = (path: string, on: boolean) => setTicked((old) => { const next = new Set(several ? old : []); if (on) next.add(path); else next.delete(path); return next; });
  const back = place?.path ? () => go(place.parent) : null;
  return (
    <Dialog close={() => done([])}>
      <div className="ask pick">
        <h2>{what.title}</h2>
        <div className="row">
          <button disabled={!back} onClick={() => back?.()}>{t`Up`}</button>
          <bdi className="cut" dir="ltr" title={place?.path ?? undefined}>{place?.path ?? t`Folders of the server`}</bdi>
        </div>
        <div className="answers">
          <Pages key={place?.path ?? ''} items={entries} height={2.4} empty={place ? place.path === null ? t`The administrator has not opened a folder of the server yet.` : t`Nothing here that fits.` : ''}>
            {(entry) => (
              <div className="item" key={entry.path}>
                {(!entry.folder || what.folder) && place?.path !== null
                  ? <input type={several ? 'checkbox' : 'radio'} aria-label={t`Choose ${entry.name}`} checked={ticked.has(entry.path)} onChange={(e) => tick(entry.path, e.target.checked)} />
                  : <span />}
                {entry.folder
                  ? <button className="name" title={entry.name} onClick={() => go(entry.path)}><div className="cut">{leftToRight(entry.name)}</div></button>
                  : <div className="cut" title={entry.name}>{leftToRight(entry.name)}</div>}
                <span className="soft">{entry.folder ? t`Folder` : size(entry.bytes ?? 0)}</span>
              </div>
            )}
          </Pages>
        </div>
        {!!place?.more && <p className="soft">{t`${place.more} more are not shown, because there are too many.`}</p>}
        {problem && <b role="alert">{problem}</b>}
        <div className="row wrap">
          <button className="main" disabled={!ticked.size || busy} onClick={() => done([...ticked])}>{t`Choose`}</button>
          {what.folder && place?.path && <button disabled={busy} onClick={() => done([place.path!])}>{t`This whole folder`}</button>}
          {what.upload && <><button disabled={busy} onClick={() => file.current!.click()}>{busy ? t`Sending…` : t`From your computer`}</button><input ref={file} type="file" hidden aria-label={t`From your computer`} accept={what.ends!.replace('.shp ', '').split(' ').join(',')} onChange={(e) => upload(e.target.files?.[0])} /></>}
          <span className="push" /><button onClick={() => done([])}>{t`Cancel`}</button>
        </div>
      </div>
    </Dialog>
  );
}
