// Maps to compare images with, and heights of the land: services online or in the own network, and files (GEO-2).
import { useState } from 'react';
import { api, type Source, type SourceCheck, type SourceOffer } from './api';
import { Dialog } from './dialog';
import { Pages } from './pages';
import { useApp } from './state';
import { t } from './language';

const KIND: Record<Source['kind'], string> = { wms: 'WMS', wmts: 'WMTS', xyz: t`Map tiles`, arcgis: 'ArcGIS', wcs: 'WCS', online: t`Built in`, file: t`Orthophoto`, folder: t`Height files` };
const where = (s: Pick<Source, 'kind' | 'local'>) => (s.kind === 'file' || s.kind === 'folder' ? t`on this computer` : s.local ? t`own network, works offline` : t`internet`);

export function SourcesDialog({ close }: { close: () => void }) {
  const app = useApp();
  const [purpose, setPurpose] = useState<Source['purpose']>('map');
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState('');
  const [checks, setChecks] = useState<Record<string, SourceCheck | string>>({});
  const listed = app.sources.filter((s) => s.purpose === purpose);
  const map = purpose === 'map';

  const check = async (source: Source) => {
    setBusy(source.id);
    const found = await api.checkSource(source.id).catch((error: Error) => error.message);
    setChecks((old) => ({ ...old, [source.id]: found }));
    setBusy('');
  };
  const addFile = async () => {
    setBusy('file');
    await app.attempt(async () => {
      const paths = await api.choose(map ? 'orthophoto' : 'heights');
      for (const path of paths) await (map ? api.addOrthophoto(path) : api.addHeights(path));
      if (paths.length) app.say(map ? t`Added. It lies under the images on the map.` : t`The height files were added.`);
    });
    setBusy('');
  };
  const remove = (source: Source) => app.confirm({
    title: t`Remove ${source.name}?`,
    about: source.kind === 'file' ? t`The copy made for the map is deleted. Your own file stays.` : source.kind === 'folder' ? t`The app forgets this folder. Your own files stay.` : t`The app forgets its address and its password. Images that were moved with it stay where they are.`,
    yes: t`Remove`,
    step: () => (source.kind === 'file' ? api.removeOrthophoto(source.id) : api.removeSource(source.id)),
  });

  if (adding) return <AddService purpose={purpose} back={() => setAdding(false)} close={close} />;
  return (
    <Dialog close={close}>
      <div className="ask">
        <h2>{t`Maps and heights`}</h2>
        <div className="row tabs">
          <button aria-pressed={map} onClick={() => setPurpose('map')}>{t`Maps`}</button>
          <button aria-pressed={!map} onClick={() => setPurpose('heights')}>{t`Heights (DTM)`}</button>
        </div>
        <p className="soft">{map ? t`Geo-registration compares your images with these. They can also lie under the images on the map.` : t`Mountains are displaced in radar images. Geo-registration corrects that with these heights.`}</p>
        <div className="answers sources">
          <Pages items={listed} height={3.6} empty={map ? t`No maps yet. Add a service or an orthophoto.` : t`No heights yet. Add a service or a folder.`}>
            {(source) => {
              const found = checks[source.id];
              const good = typeof found === 'object';
              return (
                <div className="item" key={source.id}>
                  {good && found.picture ? <img src={found.picture} alt="" /> : <span className="sign" aria-hidden="true">{source.problem || typeof found === 'string' ? '!' : good ? '✓' : map ? '▦' : '▲'}</span>}
                  <div>
                    <div className="cut" title={source.name}><b>{source.name}</b></div>
                    <div className="soft cut" role={found ? 'status' : undefined} title={[source.place, source.layer].filter(Boolean).join(' · ')}>
                      {typeof found === 'string' ? found : source.problem ?? (good ? `${found.about}${found.seconds ? ` ${t`It took ${found.seconds} seconds.`}` : ''}` : [KIND[source.kind], where(source), source.place].filter(Boolean).join(', '))}
                    </div>
                  </div>
                  <div className="row">
                    {source.kind !== 'file' && <button aria-label={t`Check ${source.name}`} disabled={!!busy || !!source.problem} onClick={() => check(source)}>{busy === source.id ? t`Checking…` : t`Check`}</button>}
                    {!source.built_in && <button className="bad" aria-label={t`Remove ${source.name}`} disabled={!!busy} onClick={() => remove(source)}>{t`Remove`}</button>}
                  </div>
                </div>
              );
            }}
          </Pages>
        </div>
        <div className="row wrap">
          <button className="main" onClick={() => setAdding(true)}>{t`Add a service`}</button>
          <button disabled={!!busy} onClick={addFile}>{busy === 'file' ? t`Preparing…` : map ? t`Add an orthophoto` : t`Add a folder of height files`}</button>
          <span className="push" /><button onClick={close}>{t`Close`}</button>
        </div>
      </div>
    </Dialog>
  );
}

/** Address, user, password and extension one after the other. A question or the numbers of a tile stay at the end. */
function joined(address: string, sign: string[], extension: string): string {
  const [, server, tile = '', question = ''] = /^(.*?)(\/[^/?]*\{z\}[^?]*)?(\?.*)?$/s.exec(address.trim())!;
  if (question.endsWith('=')) return inRow([server! + tile + question, ...sign, extension]);
  const more = extension.trim();
  if (/^[?&]/.test(more)) return inRow([server!, ...sign, tile]) + question + (question ? '&' : '?') + more.slice(1);
  return inRow([server!, ...sign, tile, more]) + question;
}

/** With one slash between them where none is. */
function inRow(parts: string[]): string {
  return parts.map((part) => part.trim()).filter(Boolean).reduce((all, part) => {
    if (all.endsWith('/') && part.startsWith('/')) return all + part.slice(1);
    return !all || /[/?&=]$/.test(all) || /^[/?&.]/.test(part) ? all + part : `${all}/${part}`;
  }, '');
}

/** The address first. The app finds out by itself what kind of service answers there. */
function AddService({ purpose, back, close }: { purpose: Source['purpose']; back: () => void; close: () => void }) {
  const app = useApp();
  const [address, setAddress] = useState('');
  const [user, setUser] = useState('');
  const [password, setPassword] = useState('');
  const [extension, setExtension] = useState('');
  const [standard, setStandard] = useState(false);
  const [offer, setOffer] = useState<SourceOffer | null>(null);
  const [layer, setLayer] = useState('');
  const [name, setName] = useState('');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const map = purpose === 'map';
  const sign = (one: string, two: string) => (standard ? [] : [user && one, password && two].filter(Boolean));
  const asked = { purpose, address: joined(address, sign('{user}', '{password}'), extension), user, password };
  const shown = joined(address, sign(user, '••••••'), extension);
  const step = async (work: () => Promise<void>) => {
    setBusy(true);
    setProblem('');
    try { await work(); } catch (error) { setProblem((error as Error).message); }
    setBusy(false);
  };
  const connect = () => step(async () => {
    const found = await api.lookAtSource(asked);
    const first = found.layers[0];
    setOffer(found);
    setLayer(first?.name ?? '');
    setName((found.layers.length === 1 && first?.title ? first.title : found.title).slice(0, 80));
  });
  const save = () => step(async () => {
    await api.addSource({ ...asked, layer, name: name.trim() });
    app.say(t`${name.trim()} was added.`);
    back();
  });
  const change = (set: (text: string) => void) => (e: React.ChangeEvent<HTMLInputElement>) => { set(e.target.value); setOffer(null); setProblem(''); };
  return (
    <Dialog close={close}>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); void (offer ? save() : connect()); }}>
        <h2>{map ? t`Add a map service` : t`Add a height service`}</h2>
        <p className="soft">{map ? t`Paste the address of a WMS, WMTS, ArcGIS or map tile service, on the internet or in your own network.` : t`Paste the address of a WCS or ArcGIS ImageServer, on the internet or in your own network.`}</p>
        <label className="field">{t`Address`}
          <input autoFocus type="text" inputMode="url" autoComplete="off" spellCheck={false} dir="ltr" required placeholder={map ? 'https://maps.example.com' : 'https://heights.example.com'} value={address} disabled={busy} onChange={change(setAddress)} />
        </label>
        <div className="columns three">
          <label>{t`User`}<input autoComplete="off" dir="ltr" value={user} disabled={busy} onChange={change(setUser)} /></label>
          <label>{t`Password`}<input type="password" autoComplete="new-password" dir="ltr" value={password} disabled={busy} onChange={change(setPassword)} /></label>
          <label>{t`Extension`}<input autoComplete="off" spellCheck={false} dir="ltr" placeholder={map ? 'wms' : 'wcs'} value={extension} disabled={busy} onChange={change(setExtension)} /></label>
        </div>
        {(user || password) && <label className="row"><input type="checkbox" checked={standard} disabled={busy} onChange={(e) => { setStandard(e.target.checked); setOffer(null); }} /> {t`Sign in separately, without the user and the password in the address`}</label>}
        {address.trim() && <p className="soft final">{t`Final address`}: <bdi dir="ltr">{shown}</bdi></p>}
        {offer && <>
          <p role="status">✓ {t`Connected: ${KIND[offer.kind]}, ${where(offer)}`}</p>
          <div className="columns">
            {offer.layers.length > 1 && <label>{t`Layer`}
              <select aria-label={t`Layer`} value={layer} onChange={(e) => { setLayer(e.target.value); setName(offer.layers.find((l) => l.name === e.target.value)!.title.slice(0, 80)); }}>
                {offer.layers.map((l) => <option key={l.name} value={l.name}>{l.title}</option>)}
              </select>
            </label>}
            <label>{t`Name in the app`}<input required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} /></label>
          </div>
        </>}
        {problem && <b role="alert">{problem}</b>}
        <div className="row">
          <button className="main" disabled={busy || !address.trim() || (!!offer && !name.trim())}>{busy ? t`Asking the service…` : offer ? t`Add` : t`Connect`}</button>
          <button type="button" disabled={busy} onClick={back}>{t`Back`}</button>
        </div>
      </form>
    </Dialog>
  );
}
