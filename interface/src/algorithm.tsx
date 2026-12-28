// Which plug-in finds the targets. Each has a library of its own, so that results never mix.
import { useEffect, useState } from 'react';
import { api, type Algorithm, type Algorithms } from './api';
import { Dialog } from './dialog';
import { Pages } from './pages';
import { useApp } from './state';
import { HOW, SATELLITE } from './text';
import { t } from './language';

export function AlgorithmDialog({ close }: { close: () => void }) {
  const app = useApp();
  const [found, setFound] = useState<Algorithms | null>(null);
  useEffect(() => { void app.attempt(async () => setFound(await api.algorithms())); }, [app.status]);
  const [busy, setBusy] = useState(false);
  const choose = async (name: string) => {
    setBusy(true);
    if (await app.attempt(() => api.chooseAlgorithm(name))) location.reload();
    else setBusy(false);
  };
  const lines: (Algorithm | string)[] = found ? [...found.installed, ...found.problems] : [];
  return (
    <Dialog close={close}>
      <div className="ask">
        <h2>{t`Algorithm`}</h2>
        <p className="soft">{t`Each algorithm has a library of its own. A change opens the images and results of the other one, and nothing is lost here.`}</p>
        <div className="answers">
          <Pages items={lines} height={5} empty={found ? t`No algorithm is installed` : ''}>
            {(one) => typeof one === 'string'
              ? <div className="item" key={one}><span aria-hidden="true">!</span><span className="soft two-lines" title={one}>{one}</span></div>
              : (
                <label className="item" key={one.name}>
                  <input type="radio" name="algorithm" checked={one.name === found!.now?.name} disabled={busy}
                    onChange={() => choose(one.name)} />
                  <div>
                    <div className="cut"><b>{one.title}</b> {one.version}</div>
                    <div className="soft cut">{[...one.satellites.map((s) => SATELLITE[s]), ...one.classes.map((c) => c.title)].join(', ')}</div>
                    <div className="soft cut">{one.kinds.map((kind) => HOW[kind]).join('; ')}</div>
                  </div>
                </label>
              )}
          </Pages>
        </div>
        <div className="row"><span className="push" /><button onClick={close}>{t`Close`}</button></div>
      </div>
    </Dialog>
  );
}
