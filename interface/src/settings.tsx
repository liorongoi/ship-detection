import { useState, type ReactNode } from 'react';
import { api } from './api';
import { AisDialog } from './ais';
import { useApp, type Theme } from './state';
import { TrainingDialog } from './training';
import { many, SATELLITE, time } from './text';

export function Settings() {
  const app = useApp();
  const [busy, setBusy] = useState('');
  const [whole, setWhole] = useState(false);
  const [photo, setPhoto] = useState('');
  const [ais, setAis] = useState('');
  const [aisFile, setAisFile] = useState('');
  const [training, setTraining] = useState(false);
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
  const layer = app.aisLayers.find((l) => l.id === ais) ?? app.aisLayers[0];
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
  const exportTraining = async () => {
    setBusy('training');
    await app.attempt(async () => {
      const [folder] = await api.choose('folder');
      if (!folder) return;
      const done = await api.exportTraining(folder);
      app.say(`${many(done.ships, 'ship')} saved in ${done.folder}${done.left_out ? `. ${many(done.left_out, 'ship')} left out, because the image files are not there any more` : ''}`);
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
        <Line name="Outlines and wakes as shapefiles" about="Two more files for each image, beside the one with the ships">
          <input type="checkbox" aria-label="Outlines and wakes" checked={status.extra_shapefiles} onChange={(e) => app.attempt(() => api.setExtraShapefiles(e.target.checked))} />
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
        <Line name="AIS" about={layer ? `${layer.name}: ${many(layer.ships, 'ship')}, ${layer.first_utc ? `${time(layer.first_utc)} to ${time(layer.last_utc!)} UTC` : 'without times, so it is only shown'}` : 'Ship positions from a file, to compare with the ships in the images'}>
          {layer && <>
            <select className="short" aria-label="AIS file" value={layer.id} onChange={(e) => setAis(e.target.value)}>
              {app.aisLayers.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
            <button className="bad" onClick={() => app.confirm({
              title: `Remove ${layer.name}?`,
              about: 'Its positions and its matches are taken away. Your own file stays.',
              yes: 'Remove',
              step: () => api.removeAis(layer.id),
            })}>Remove</button>
          </>}
          <button onClick={() => app.attempt(async () => setAisFile((await api.choose('ais'))[0] ?? ''))}>Add</button>
        </Line>
        <Line name="Backup" about={`The whole library in one file. It is in ${status.folder}, with ${status.free_disk_gb.toLocaleString('en')} GB free`}>
          <label className="soft"><input type="checkbox" checked={whole} onChange={(e) => setWhole(e.target.checked)} />With image files</label>
          <button disabled={!!busy} onClick={save}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
          <button disabled={!!busy} onClick={restore}>{busy === 'restore' ? 'Reading…' : 'Restore'}</button>
        </Line>
        <Line name="Training data" about={app.now.training ? 'A detector is being trained. Images wait until it ends' : 'The ships you reviewed. They improve the detectors here, or go with their pixels to a folder you choose'}>
          <button onClick={() => setTraining(true)}>{app.now.training ? 'Training…' : 'Train'}</button>
          <button disabled={!!busy} onClick={exportTraining}>{busy === 'training' ? 'Saving…' : 'Export'}</button>
        </Line>
        <Line name="Processor" about={status.graphics_card || 'Less for ship finding leaves more for your other programs'}>
          <select aria-label="Processor" title="Counts for jobs that begin or are resumed from now on" value={status.processor} onChange={(e) => app.attempt(() => api.limitProcessor(e.target.value as typeof status.processor))}>
            <option value="all">Use all of it</option><option value="half">Use half</option><option value="quarter">Use a quarter</option>
          </select>
        </Line>
        <Line name="Self-test" about="Finds the ships in test images and compares. The log for support holds no images">
          <b>{TEST[status.self_test]}</b>
          <button disabled={status.self_test === 'running'} onClick={() => app.attempt(api.selfTest)}>Run</button>
          <button onClick={() => app.attempt(async () => {
            const [path] = await api.choose('new_log');
            if (!path) return;
            await api.saveLog(path);
            app.say(`Saved as ${path}`);
          })}>Save log</button>
        </Line>
        <Line name="Internet" about={status.air_gapped ? 'Air-gapped: the app contacts nothing outside this computer' : 'Online: search and download images, and use online maps'}>{status.can_go_online
          ? <select aria-label="Internet" value={status.air_gapped ? 'off' : 'on'} onChange={(e) => app.attempt(() => api.setOnline(e.target.value === 'on'))}>
              <option value="off">Air-gapped</option><option value="on">Online</option>
            </select>
          : <b>Not in this installation</b>}</Line>
        <Line name="Version" about={`${packages.models.length ? `Finds ships in ${packages.models.map((s) => SATELLITE[s]).join(', ')} images` : 'No detector is installed'}. ${packages.coastline ? 'With coastline' : 'The coastline is missing, so detections on land stay'}`}><b>{status.version}</b></Line>
        <Line name="Close the app" about="Closing only the browser window lets a job go on">
          <button onClick={() => app.confirm({
            title: 'Close the app?',
            about: 'A running job is paused and keeps its progress. Open the app again from its icon.',
            yes: 'Close the app',
            step: api.close,
          })}>Close</button>
        </Line>
      </section>
      {training && <TrainingDialog close={() => setTraining(false)} />}
      {aisFile && <AisDialog path={aisFile} close={() => setAisFile('')} />}
    </div>
  );
}

const TEST = { none: 'Not yet run', running: 'Running, a few minutes', passed: 'Passed', failed: 'Failed' };

function Line({ name, about, children }: { name: string; about: string; children: ReactNode }) {
  return <div className="set"><div>{name}<small className="cut">{about}</small></div><div className="row">{children}</div></div>;
}
