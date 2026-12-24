import type { ReactNode } from 'react';
import { api } from './api';
import { useApp, type Theme } from './state';
import { SATELLITE } from './text';

export function Settings() {
  const app = useApp();
  const status = app.status;
  if (!status) return null;
  const { packages } = status;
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
        <Line name="Library" about={status.folder}><b>{status.free_disk_gb.toLocaleString('en')} GB free</b></Line>
        <Line name="Ship detectors" about="One for each satellite, installed with the app">
          <b>{packages.models.length ? packages.models.map((s) => SATELLITE[s]).join(', ') : 'Not installed'}</b>
        </Line>
        <Line name="Coastline" about="Removes detections on land, and skips land to save time"><b>{packages.coastline ? 'Installed' : 'Not installed'}</b></Line>
        <Line name="Internet" about="Air-gapped, the app contacts nothing outside this computer"><b>{status.air_gapped ? 'Not used' : 'Allowed'}</b></Line>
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
