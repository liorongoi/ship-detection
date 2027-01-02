// Review: a job's images on the left, and their targets as small pictures or on the map.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useVisible } from './alerts';
import { api, type Workflow } from './api';
import { Gallery } from './gallery';
import { imageName } from './jobs';
import { MapView, type MapHandle } from './map';
import { Panel } from './panel';
import { useApp, useKept } from './state';
import { many, t } from './language';

export function Review({ dark }: { dark: boolean }) {
  const app = useApp();
  const [panel, setPanel] = useKept<'open' | 'closed'>('panel', 'open');
  const map = useRef<MapHandle>(null);
  const toMap = useRef<() => void>(null);
  const workflow = app.workflows.find((w) => w.id === app.jobId);
  const fresh = useFresh(workflow);
  const job = app.groups.find((g) => g.id === app.jobId);
  const image = app.images.find((i) => i.id === app.imageId);
  const newest = app.jobImages.filter((i) => fresh.has(i.id)).sort((a, b) => b.time_utc.localeCompare(a.time_utc))[0];
  const open = panel === 'open';
  // The targets of one image are shown although its job has more, so the line above says it.
  const about = app.view === 'map' ? image : app.single ? image : undefined;

  const bar: ReactNode = (
    <>
      <h2>{t`Review`}</h2>
      <button aria-pressed={open} title={open ? t`Hides the list of jobs and images` : t`Shows the list of jobs and images`} onClick={() => setPanel(open ? 'closed' : 'open')}>{t`Job list`}</button>
      <div className="pair" role="group" aria-label={t`View`}>
        <button aria-pressed={app.view === 'gallery'} title={t`Every target as a small picture`} onClick={() => app.review('gallery')}>{t`Gallery`}</button>
        <button aria-pressed={app.view === 'map'} title={t`The targets in their image, on the map`} onClick={() => (toMap.current ?? (() => app.review('map')))()}>{t`Map`}</button>
      </div>
      {!open && app.jobId !== null && <b className="cut">{job?.name ?? t`Not in a job`}</b>}
      {about && (
        <span className="row only">
          <span className="cut">{imageName(about)}</span>
          <button className="plain" aria-label={t`Show all images`} title={t`Show all images`} onClick={() => app.pick(null)}>✕</button>
        </span>
      )}
      {newest && <button className="arrived" title={t`Opens the newest one`} onClick={() => app.pick(newest.id)}>{many(fresh.size, 'new result')}</button>}
    </>
  );
  return (
    <div className={`review${open ? '' : ' alone'}`}>
      {open && <Panel map={map} fresh={fresh} />}
      {app.view === 'map' ? (
        <div className="on-map">
          <div className="row">{bar}</div>
          <MapView key={String(dark)} dark={dark} handle={map} />
        </div>
      ) : <Gallery dark={dark} bar={bar} toMap={toMap} />}
    </div>
  );
}

/**
 * The images that came into this job by themselves and were not opened yet. While the job is open
 * here, the operator sees them arrive, so they need no alert any more.
 */
function useFresh(one: Workflow | undefined): Set<string> {
  const app = useApp();
  const [fresh, setFresh] = useState(kept);
  kept = fresh;
  /** The marks of the open job, changed. */
  const mark = (job: string, change: (ids: string[]) => string[]) => setFresh((old) => ({ ...old, [job]: new Set(change([...(old[job] ?? NONE)])) }));
  const visible = useVisible();
  const id = one?.id ?? '';
  const unseen = one?.counts.unseen ?? 0;
  const its = fresh[id] ?? NONE;
  useEffect(() => {
    if (!id || !unseen || !visible) return;
    let here = true;
    void app.attempt(async () => {
      const items = await api.workflowItems(id);
      if (!here) return;
      const more = items.filter((i) => !i.seen && i.state === 'done' && i.image_id).map((i) => i.image_id!);
      const failed = items.filter((i) => !i.seen && i.state === 'failed').length;
      mark(id, (ids) => [...ids, ...more]);
      if (failed) app.say(t`${many(failed, 'image')} of this job failed. Press Workflow to see why.`);
      await api.actOnWorkflow(id, 'seen');
    });
    return () => { here = false; };
  }, [id, unseen, visible]);
  useEffect(() => {
    if (app.imageId && its.has(app.imageId)) mark(id, (ids) => ids.filter((i) => i !== app.imageId));
  }, [app.imageId, its]);
  return its;
}
const NONE = new Set<string>();
/** By job. Stays while other screens are open. */
let kept: Record<string, Set<string>> = {};
