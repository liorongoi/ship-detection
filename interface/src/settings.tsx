import { useState, type ReactNode } from 'react';
import { api } from './api';
import { AisDialog } from './ais';
import { useApp, type Theme } from './state';
import { AlgorithmDialog } from './algorithm';
import { TrainingDialog } from './training';
import { SATELLITE, time } from './text';
import { language, many, t, type Language } from './language';

export function Settings() {
  const app = useApp();
  const [busy, setBusy] = useState('');
  const [whole, setWhole] = useState(false);
  const [photo, setPhoto] = useState('');
  const [ais, setAis] = useState('');
  const [aisFile, setAisFile] = useState('');
  const [algorithms, setAlgorithms] = useState(false);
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
      if (paths.length) app.say(t`Added. It lies under the images on the map.`);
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
      app.say(t`Saved as ${path}`);
    });
    setBusy('');
  };
  const exportTraining = async () => {
    setBusy('training');
    await app.attempt(async () => {
      const [folder] = await api.choose('folder');
      if (!folder) return;
      const done = await api.exportTraining(folder);
      app.say(t`${many(done.targets, 'target')} saved in ${done.folder}${done.left_out ? t`. ${many(done.left_out, 'target')} left out, because the image files are not there any more` : ''}`);
    });
    setBusy('');
  };
  const restore = async () => {
    await app.attempt(async () => {
      const [path] = await api.choose('backup');
      if (!path) return;
      app.confirm({
        title: t`Restore this backup?`,
        about: t`The app closes. When you open it again, the backup takes the place of the present library, which is kept in a folder named “before restore”.`,
        yes: t`Restore and close the app`,
        step: async () => {
          setBusy('restore');
          app.say(t`Reading the backup.`);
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
        <h2>{t`Settings`}</h2>
        <Line name={t`Colours`} about={t`Light, dark, or the same as Windows`}>
          <select aria-label={t`Colours`} value={app.theme} onChange={(e) => app.setTheme(e.target.value as Theme)}>
            <option value="system">{t`Match Windows`}</option><option value="light">{t`Light`}</option><option value="dark">{t`Dark`}</option>
          </select>
        </Line>
        <Line name="Language / שפה" about={t`The page loads again. The messages, the insights and the report follow too`}>
          <select aria-label="Language" value={language} onChange={(e) => app.attempt(async () => { await api.setLanguage(e.target.value as Language); location.reload(); })}>
            <option value="en">English</option><option value="he">עברית</option>
          </select>
        </Line>
        <Line name={t`Algorithm`} about={status.algorithm ? (packages.models.length ? t`Reads ${packages.models.map((s) => SATELLITE[s]).join(', ')}` : t`It is not installed here, so its results are only shown`) : t`No algorithm is installed`}>
          {status.algorithm && <b>{status.algorithm.title}</b>}
          <button onClick={() => setAlgorithms(true)}>{t`Choose`}</button>
        </Line>
        <Line name={t`Copy chosen images into the library`} about={t`Otherwise they stay in their own folder. Originals are never changed`}>
          <input type="checkbox" aria-label={t`Copy chosen images`} checked={app.copy} onChange={(e) => app.setCopy(e.target.checked)} />
        </Line>
        <Line name={app.wakes ? t`Outlines and wakes as shapefiles` : t`Outlines as shapefiles`} about={status.algorithm?.shape === 'area' ? t`Always on, because this algorithm finds areas` : app.wakes ? t`Two more files for each image, beside the one with the targets` : t`One more file for each image, beside the one with the targets`}>
          <input type="checkbox" aria-label={app.wakes ? t`Outlines and wakes as shapefiles` : t`Outlines as shapefiles`} checked={status.extra_shapefiles} disabled={status.algorithm?.shape === 'area'} onChange={(e) => app.attempt(() => api.setExtraShapefiles(e.target.checked))} />
        </Line>
        <Line name={t`Orthophotos`} about={t`Your own GeoTIFF or MBTiles pictures, under the images on the map`}>
          {chosen && <>
            <select className="short" aria-label={t`Orthophoto`} value={chosen.id} onChange={(e) => setPhoto(e.target.value)}>
              {app.orthophotos.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <button className="bad" onClick={() => app.confirm({
              title: t`Remove ${chosen.name}?`,
              about: t`The copy made for the map is deleted. Your own file stays.`,
              yes: t`Remove`,
              step: () => api.removeOrthophoto(chosen.id),
            })}>{t`Remove`}</button>
          </>}
          <button disabled={!!busy} onClick={addPhotos}>{busy === 'photo' ? t`Preparing…` : t`Add`}</button>
        </Line>
        {(status.algorithm?.features.includes('ais') || layer) && <Line name={t`AIS`} about={layer ? `${layer.name}: ${many(layer.targets, 'target')}, ${layer.first_utc ? t`${time(layer.first_utc)} to ${time(layer.last_utc!)} UTC` : t`without times, so it is only shown`}` : t`Target positions from a file, to compare with the targets in the images`}>
          {layer && <>
            <select className="short" aria-label={t`AIS file`} value={layer.id} onChange={(e) => setAis(e.target.value)}>
              {app.aisLayers.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
            <button className="bad" onClick={() => app.confirm({
              title: t`Remove ${layer.name}?`,
              about: t`Its positions and its matches are taken away. Your own file stays.`,
              yes: t`Remove`,
              step: () => api.removeAis(layer.id),
            })}>{t`Remove`}</button>
          </>}
          <button onClick={() => app.attempt(async () => setAisFile((await api.choose('ais'))[0] ?? ''))}>{t`Add`}</button>
        </Line>}
        <Line name={t`Backup`} about={t`The whole library in one file. It is in ${status.folder}, with ${status.free_disk_gb.toLocaleString('en')} GB free`}>
          <label className="soft"><input type="checkbox" checked={whole} onChange={(e) => setWhole(e.target.checked)} />{t`With image files`}</label>
          <button disabled={!!busy} onClick={save}>{busy === 'save' ? t`Saving…` : t`Save`}</button>
          <button disabled={!!busy} onClick={restore}>{busy === 'restore' ? t`Reading…` : t`Restore`}</button>
        </Line>
        <Line name={t`Training data`} about={app.now.training ? t`A detector is being trained. Images wait until it ends` : status.algorithm?.learns ? t`The targets you reviewed. They improve the detectors here, or go with their pixels to a folder you choose` : t`The targets you reviewed, with their pixels, in a folder you choose. They can improve an algorithm`}>
          {status.algorithm?.learns && <button onClick={() => setTraining(true)}>{app.now.training ? t`Training…` : t`Train`}</button>}
          <button disabled={!!busy} onClick={exportTraining}>{busy === 'training' ? t`Saving…` : t`Export`}</button>
        </Line>
        <Line name={t`Processor`} about={status.graphics_card || t`Less for target finding leaves more for your other programs`}>
          <select aria-label={t`Processor`} title={t`Counts for runs that begin or are resumed from now on`} value={status.processor} onChange={(e) => app.attempt(() => api.limitProcessor(e.target.value as typeof status.processor))}>
            <option value="all">{t`Use all of it`}</option><option value="half">{t`Use half`}</option><option value="quarter">{t`Use a quarter`}</option>
          </select>
        </Line>
        <Line name={t`Self-test`} about={t`Runs each algorithm on its test images and compares. The log for support holds no images`}>
          <b>{TEST[status.self_test]}</b>
          <button disabled={status.self_test === 'running'} onClick={() => app.attempt(api.selfTest)}>{t`Run`}</button>
          <button onClick={() => app.attempt(async () => {
            const [path] = await api.choose('new_log');
            if (!path) return;
            await api.saveLog(path);
            app.say(t`Saved as ${path}`);
          })}>{t`Save log`}</button>
        </Line>
        <Line name={t`Internet`} about={status.air_gapped ? t`Air-gapped: the app contacts nothing outside this computer` : t`Online: search and download images, and use online maps`}>{status.can_go_online
          ? <select aria-label={t`Internet`} value={status.air_gapped ? 'off' : 'on'} onChange={(e) => app.attempt(() => api.setOnline(e.target.value === 'on'))}>
              <option value="off">{t`Air-gapped`}</option><option value="on">{t`Online`}</option>
            </select>
          : <b>{t`Not in this installation`}</b>}</Line>
        <Line name={t`Version`} about={packages.coastline ? t`With coastline` : t`The coastline is missing, so land and water are not told apart`}><b>{status.version}</b></Line>
        <Line name={t`Close the app`} about={t`Closing only the browser window lets a run go on`}>
          <button onClick={() => app.confirm({
            title: t`Close the app?`,
            about: t`A run that is under way is paused and keeps its progress. Open the app again from its icon.`,
            yes: t`Close the app`,
            step: api.close,
          })}>{t`Close`}</button>
        </Line>
      </section>
      {training && <TrainingDialog close={() => setTraining(false)} />}
      {algorithms && <AlgorithmDialog close={() => setAlgorithms(false)} />}
      {aisFile && <AisDialog path={aisFile} close={() => setAisFile('')} />}
    </div>
  );
}

const TEST = { none: t`Not yet run`, running: t`Running, a few minutes`, passed: t`Passed`, failed: t`Failed` };

function Line({ name, about, children }: { name: string; about: string; children: ReactNode }) {
  return <div className="set"><div>{name}<small className="cut">{about}</small></div><div className="row">{children}</div></div>;
}
