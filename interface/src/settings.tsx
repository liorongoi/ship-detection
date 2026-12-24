import { useState, type ReactNode } from 'react';
import { api } from './api';
import { useApp, type Theme } from './state';
import { SATELLITE } from './text';

export function Settings() {
  const app = useApp();
  const [busy, setBusy] = useState('');
  const [whole, setWhole] = useState(false);
  const [photo, setPhoto] = useState('');
  const status = app.status;
  if (!status) return null;
  const { packages } = status;
  const chosen = app.orthophotos.find((o) => o.id === photo) ?? app.orthophotos[0];
  const addPhotos = async () => {
    setBusy('photo');
    await app.attempt(async () => {
      const paths = await api.choose('orthophoto');
      for (const path of paths) await api.addOrthophoto(path);
      if (paths.length) app.say('Added. It lies under the images on the map.');
    });
    setBusy('');
  };
  const save = async () => {
    setBusy('save');
    await app.attempt(async () => {
      const [path] = await api.choose('new_backup');
      if (!path) return;
      await api.backup(path, whole);
      app.say(`Saved as ${path}`);
    });
    setBusy('');
  };
  const restore = async () => {
    await app.attempt(async () => {
      const [path] = await api.choose('backup');
      if (!path) return;
      app.confirm({
        title: 'Restore this backup?',
        about: 'The app closes. When you open it again, the backup takes the place of the present library, which is kept in a folder named “before restore”.',
        yes: 'Restore and close the app',
        step: async () => {
          setBusy('restore');
          app.say('Reading the backup.');
          try {
            await api.restore(path);
            await api.close();
          } finally {
            setBusy('');
          }
        },
      });
    });
  };
  return (
    <div className="options">
      <section>
        <h2>Settings</h2>
        <Line name="Colours" about="Light, dark, or the same as Windows">
          <select aria-label="Colours" value={app.theme} onChange={(e) => app.setTheme(e.target.value as Theme)}>
            <option value="system">Match Windows</option><option value="light">Light</option><option value="dark">Dark</option>
          </select>
        </Line>
        <Line name="Copy chosen images into the library" about="Otherwise they stay in their own folder. Originals are never changed">
          <input type="checkbox" aria-label="Copy chosen images" checked={app.copy} onChange={(e) => app.setCopy(e.target.checked)} />
        </Line>
        <Line name="Orthophotos" about="Your own GeoTIFF or MBTiles pictures, under the images on the map">
          {chosen && <>
            <select className="short" aria-label="Orthophoto" value={chosen.id} onChange={(e) => setPhoto(e.target.value)}>
              {app.orthophotos.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <button className="bad" onClick={() => app.confirm({
              title: `Remove ${chosen.name}?`,
              about: 'The copy made for the map is deleted. Your own file stays.',
              yes: 'Remove',
              step: () => api.removeOrthophoto(chosen.id),
            })}>Remove</button>
          </>}
          <button disabled={!!busy} onClick={addPhotos}>{busy === 'photo' ? 'Preparing…' : 'Add'}</button>
        </Line>
        <Line name="Backup" about="Images, decisions and drawn ships in one file, for safety or for another computer">
          <label className="soft"><input type="checkbox" checked={whole} onChange={(e) => setWhole(e.target.checked)} />With image files</label>
          <button disabled={!!busy} onClick={save}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
          <button disabled={!!busy} onClick={restore}>{busy === 'restore' ? 'Reading…' : 'Restore'}</button>
        </Line>
        <Line name="Library" about={status.folder}><b>{status.free_disk_gb.toLocaleString('en')} GB free</b></Line>
        <Line name="Ship detectors" about="One for each satellite, installed with the app">
          <b>{packages.models.length ? packages.models.map((s) => SATELLITE[s]).join(', ') : 'Not installed'}</b>
        </Line>
        <Line name="Coastline" about="Removes detections on land, and skips land to save time"><b>{packages.coastline ? 'Installed' : 'Not installed'}</b></Line>
        <Line name="Internet" about={status.air_gapped ? 'Air-gapped: the app contacts nothing outside this computer' : 'Online: search and download images, and use online maps'}>{status.can_go_online
          ? <select aria-label="Internet" value={status.air_gapped ? 'off' : 'on'} onChange={(e) => app.attempt(() => api.setOnline(e.target.value === 'on'))}>
              <option value="off">Air-gapped</option><option value="on">Online</option>
            </select>
          : <b>Not in this installation</b>}</Line>
        <Line name="Version" about="Map data: ESA WorldCover 2021, Natural Earth, Satlas (Allen Institute for AI)"><b>{status.version}</b></Line>
        <Line name="Close the app" about="Closing only the browser window lets a job go on">
          <button onClick={() => app.confirm({
            title: 'Close the app?',
            about: 'A running job is paused and keeps its progress. Open the app again from its icon.',
            yes: 'Close the app',
            step: api.close,
          })}>Close</button>
        </Line>
      </section>
    </div>
  );
}

function Line({ name, about, children }: { name: string; about: string; children: ReactNode }) {
  return <div className="set"><div>{name}<small className="cut">{about}</small></div><div className="row">{children}</div></div>;
}
