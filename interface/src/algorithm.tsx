// Which plug-in finds the targets. The app runs one in each library, so that results never mix.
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
  const lines: (Algorithm | string)[] = found ? [...found.installed, ...found.problems] : [];
  return (
    <Dialog close={close}>
      <div className="ask">
        <h2>{t`Algorithm`}</h2>
        <p className="soft">{found?.may_change === false
          ? t`This library already has results, so its algorithm stays. Start another library for another algorithm.`
          : t`Each library uses one algorithm. You can change it until the first run.`}</p>
        <div className="answers">
          <Pages items={lines} height={5} empty={found ? t`No algorithm is installed` : ''}>
            {(one) => typeof one === 'string'
              ? <div className="item" key={one}><span aria-hidden="true">!</span><span className="soft two-lines" title={one}>{one}</span></div>
              : (
                <label className="item" key={one.name}>
                  <input type="radio" name="algorithm" checked={one.name === found!.now?.name} disabled={!found!.may_change && one.name !== found!.now?.name}
                    onChange={() => app.attempt(() => api.chooseAlgorithm(one.name))} />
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
