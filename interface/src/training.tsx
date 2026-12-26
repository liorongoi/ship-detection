// Training the detectors on the operator's own reviewed ships, and choosing which version works (DET-9).
import { useEffect, useState } from 'react';
import { api, type OwnDetector, type OwnTraining } from './api';
import { Dialog } from './dialog';
import { useApp } from './state';
import { DETECTOR, many, percent, time } from './text';

export function TrainingDialog({ close }: { close: () => void }) {
  const app = useApp();
  const [own, setOwn] = useState<OwnTraining | null>(null);
  const [busy, setBusy] = useState(false);
  const running = app.now.training;
  const changed = app.now.library;
  useEffect(() => { void app.attempt(async () => setOwn(await api.detectors())); }, [changed]);
  const ask = async (step: () => Promise<void>) => {
    setBusy(true);
    await app.attempt(step);
    setBusy(false);
  };
  return (
    <Dialog close={close}>
      <div className="ask">
        <h2>Train the detectors</h2>
        <span className="soft">A detector learns from the ships that you accepted, changed or drew, and from those that you declined. It needs an NVIDIA graphics card. Nothing leaves this computer.</span>
        {running && (
          <div role="status">
            <b>{DETECTOR[running.satellite]}: {running.stage}{running.progress != null && `, ${percent(running.progress)}`}</b>
            <div className="bar"><i style={{ width: `${(running.progress ?? 0) * 100}%` }} /></div>
          </div>
        )}
        {own?.problem && !running && <b role="alert">{own.problem}</b>}
        {own?.detectors.map((detector) => (
          <Detector key={detector.satellite} detector={detector} busy={busy || !!running} ask={ask} />
        ))}
        <div className="row">
          {running && <button className="bad" disabled={busy} onClick={() => ask(api.stopTraining)}>Stop training</button>}
          <button onClick={close}>Close</button>
        </div>
      </div>
    </Dialog>
  );
}

function Detector({ detector, busy, ask }: { detector: OwnDetector; busy: boolean; ask: (step: () => Promise<void>) => void }) {
  const { satellite, versions } = detector;
  const name = DETECTOR[satellite];
  const chosen = versions.find((v) => v.in_use);
  // The newest and the one in use, so that the window never grows out of the screen.
  const shown = versions.filter((v, i) => v.in_use || i === versions.length - 1).reverse();
  return (
    <div role="region" aria-label={name}>
      <div className="set">
        <div>{name}<small className="soft">{detector.missing ?? `Reviewed: ${many(detector.ships, 'ship')} and ${detector.others.toLocaleString('en')} declined, in ${many(detector.images, 'image')}`}</small></div>
        <div className="row">
          {versions.length > 0 && (
            <select aria-label={`Version for ${name}`} title="Counts for images that are processed from now on" disabled={busy} value={chosen?.id ?? ''} onChange={(e) => ask(() => api.useVersion(satellite, e.target.value || null))}>
              <option value="">Use the original</option>
              {versions.map((v) => <option key={v.id} value={v.id}>Use training {v.number}</option>)}
            </select>
          )}
          <button disabled={busy || !!detector.missing} onClick={() => ask(() => api.train(satellite))}>Train</button>
        </div>
      </div>
      {versions.length > 0 && (
        <table className="versions">
          <thead><tr><th>Version</th><th>Ships found</th><th>False ships</th></tr></thead>
          <tbody>
            {shown.map((v) => (
              <tr key={v.id} title={`Learned from ${many(v.ships, 'ship')} and ${v.others.toLocaleString('en')} declined`}>
                <td>Training {v.number} <span className="soft">{time(v.made_utc).slice(0, 10)}</span></td>
                <td>{v.after.found} of {v.checked}, <span className="soft">original {v.before.found}</span></td>
                <td>{v.after.false}, <span className="soft">original {v.before.false}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
