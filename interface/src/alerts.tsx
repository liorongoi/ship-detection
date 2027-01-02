// Tells the operator that the workflow of a job has new results.
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Workflow } from './api';
import { BELL } from './flow';
import { Icon } from './icon';
import { useApp } from './state';
import { many, t } from './language';

/** Whether the page can be seen now, and not only is open. */
export function useVisible(): boolean {
  const [visible, set] = useState(document.visibilityState === 'visible');
  useEffect(() => {
    const look = () => set(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', look);
    return () => document.removeEventListener('visibilitychange', look);
  }, []);
  return visible;
}

/** New results: an alert that stays until it is answered, or the results themselves. */
export function Alerts({ quiet }: { quiet: boolean }) {
  const app = useApp();
  const [later, setLater] = useState<Record<string, number>>({});
  const told = useRef<Record<string, number>>({});
  const fresh = useMemo(() => app.workflows.filter((w) => w.counts.unseen > 0), [app.workflows]);
  const visible = useVisible();
  const here = (one: Workflow) => visible && (app.screen === 'jobs' || app.screen === 'review') && app.jobId === one.id;
  useEffect(() => {
    for (const one of fresh) {
      const before = told.current[one.id] ?? 0;
      if (one.counts.unseen <= before || here(one)) continue;
      if (one.plan.notify === 'screen') {
        if (quiet || before) continue; // not over a question, and once until it was seen
        app.openJob(one.id, true);
      } else if ('Notification' in window && Notification.permission === 'granted') {
        const note = new Notification(one.name, { body: fresher(one), tag: one.id, icon: '/icon.png' });
        note.onclick = () => { window.focus(); app.openJob(one.id); };
      }
      told.current[one.id] = one.counts.unseen;
    }
    const seen = (id: string) => !fresh.some((w) => w.id === id);
    for (const id of Object.keys(told.current)) if (seen(id)) delete told.current[id];
    // The next results count from the beginning again.
    if (Object.keys(later).some(seen)) setLater((old) => Object.fromEntries(Object.entries(old).filter(([id]) => !seen(id))));
  }, [fresh, quiet, visible]);
  // After Later it comes back only when there is more.
  const shown = fresh.filter((w) => w.plan.notify === 'alert' && !here(w) && w.counts.unseen > (later[w.id] ?? 0));
  const [first] = shown;
  if (!first) return null;
  return (
    <div className="alert" role="alert">
      <Icon path={BELL} />
      <div><b className="cut">{first.name}</b><span>{fresher(first)}</span>{shown.length > 1 && <span className="soft">{t`and ${many(shown.length - 1, 'other job')}`}</span>}</div>
      <div className="row">
        <button onClick={() => setLater((old) => ({ ...old, [first.id]: first.counts.unseen }))}>{t`Later`}</button>
        <button className="main" onClick={() => app.openJob(first.id)}>{t`Open the results`}</button>
      </div>
    </div>
  );
}

const fresher = ({ counts }: Workflow) => t`${many(counts.unseen, 'new result')}, ${many(counts.unseen_targets, 'target')}`;
