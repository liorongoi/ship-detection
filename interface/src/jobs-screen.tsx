// Every job, and what came of it. A job can have a workflow, which finds and searches new images by itself.
import { useEffect, useState } from 'react';
import { useVisible } from './alerts';
import { api, type Group, type Image, type Workflow, type WorkflowItem } from './api';
import { Flow, MODE, SOURCE, type Mode } from './flow';
import { remove, rename } from './groups';
import { Icon } from './icon';
import { Bar, imageName, note } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { SATELLITE, time } from './text';
import { leftToRight, many, t } from './language';
import { Editor } from './workflow-editor';

const STATE: Record<Workflow['state'], { name: string; look: string }> = {
  active: { name: t`Active`, look: 'running' }, paused: { name: t`paused`, look: 'paused' }, ended: { name: t`Finished`, look: 'reviewed' },
};
const ITEM: Record<WorkflowItem['state'], { name: string; sign: string; look: string }> = {
  arriving: { name: t`Being copied`, sign: '…', look: 'queued' }, found: { name: t`Waiting`, sign: '…', look: 'queued' },
  fetching: { name: t`Downloading`, sign: '↓', look: 'running' }, ready: { name: t`Waiting`, sign: '…', look: 'queued' },
  registering: { name: t`Geo-registration`, sign: '▶', look: 'running' }, searching: { name: t`Searching`, sign: '▶', look: 'running' },
  done: { name: t`Done`, sign: '✓', look: 'reviewed' }, failed: { name: t`Failed`, sign: '!', look: 'failed' }, skipped: { name: t`Left out`, sign: '–', look: 'none' },
};
export function JobsScreen({ dark }: { dark: boolean }) {
  const app = useApp();
  const [editing, edit] = useState<Editing | null>(null);
  const chosen = app.groups.find((g) => g.id === app.jobId) ?? app.groups[0];
  const workflowOf = (group: Group) => app.workflows.find((w) => w.id === group.id);
  const workflow = chosen && workflowOf(chosen);
  if (editing) {
    return <Editor key={editing.old?.id ?? editing.to ?? 'new'} old={editing.old ?? null} to={editing.to} dark={dark} close={(id) => { edit(null); if (id) app.openJob(id); }} />;
  }
  return (
    <div className="map jobview">
      <section className="side">
        <div className="row"><h2>{t`Jobs`}</h2><span className="push" /><button className="main" onClick={() => edit({})}>{t`New job`}</button></div>
        <Pages items={app.groups} height={4.9} mark={chosen?.id} at={app.groups.findIndex((g) => g === chosen)} empty={t`No jobs yet.`}>
          {(group) => <Row key={group.id} group={group} workflow={workflowOf(group)} chosen={group === chosen} />}
        </Pages>
      </section>
      {workflow ? <Results key={workflow.id} one={workflow} edit={() => edit({ old: workflow })} />
        : chosen ? <Plain key={chosen.id} group={chosen} add={() => edit({ to: chosen.id })} />
          : (
            <section className="results start">
              <div>
                <h2>{t`Let a job work by itself`}</h2>
                <p>{t`A job can look for new images, search each one for targets, and tell you when there are results.`}</p>
              </div>
              <div className="modes">{(Object.keys(MODE) as Mode[]).map((mode) => <div key={mode}><Icon path={MODE[mode].icon} /><b>{MODE[mode].name}</b><span>{MODE[mode].about}</span></div>)}</div>
              <button className="main" onClick={() => edit({})}>{t`New job`}</button>
            </section>
          )}
    </div>
  );
}

/** A new job, a workflow for the job `to`, or another plan for `old`. */
interface Editing { old?: Workflow; to?: string }

function Row({ group, workflow: one, chosen }: { group: Group; workflow?: Workflow; chosen: boolean }) {
  const app = useApp();
  const images = app.images.filter((i) => i.group_id === group.id);
  return (
    <div className="item" data-state={one ? STATE[one.state].look : 'none'} aria-selected={chosen}>
      <Icon path={one ? MODE[one.plan.mode].icon : FILES} />
      <button className="name" onClick={() => app.openJob(group.id)}>
        <div className="cut">{group.name}</div>
        <span className="soft cut">{one ? MODE[one.plan.mode].name : t`Without a workflow`}</span>
        <span className="soft cut">{one ? resultLine(one) : targetLine(images)}</span>
      </button>
      {one && <span className="state two">{one.problem && one.state === 'active' ? <b className="wrong">{t`Problem`}</b> : STATE[one.state].name}{one.counts.unseen > 0 && <><br /><i className="new">{t`${one.counts.unseen} new`}</i></>}</span>}
    </div>
  );
}
const FILES = 'M4 7h6l2 2h8v10H4zM7 4h10';

/** A job whose images the operator adds. */
function Plain({ group, add }: { group: Group; add: () => void }) {
  const app = useApp();
  const images = app.images.filter((i) => i.group_id === group.id);
  return (
    <section className="results by-hand">
      <div className="row wrap">
        <h2 className="cut">{group.name}</h2><span className="push" />
        <button className="main" disabled={!images.length} onClick={() => app.review('gallery', group.id)}>{t`Review`}</button>
        <button onClick={add}>{t`Add a workflow`}</button>
        <button onClick={() => rename(app, group)}>{t`Rename`}</button>
        <button className="bad" onClick={() => remove(app, group, images)}>{t`Delete`}</button>
      </div>
      <p className="soft">{t`You add the images of this job yourself. With a workflow it finds new ones and searches them.`}</p>
      <Pages items={images} height={3.6} empty={t`It holds no images.`}>
        {(image) => (
          <div className="item" key={image.id} data-state="none">
            <span aria-hidden="true">·</span>
            <div className="name"><div className="cut">{imageName(image)}</div><span className="soft cut">{note(image, app.jobOf(image.id))}</span></div>
            <div className="row"><button onClick={() => app.show(image.id)}>{t`Show`}</button></div>
          </div>
        )}
      </Pages>
    </section>
  );
}

const targetLine = (images: Image[]) => `${many(images.length, 'image')}, ${many(images.reduce((sum, i) => sum + i.targets, 0), 'target')}`;
const resultLine = (one: Workflow) => `${many(one.counts.done, 'image')}, ${many(one.counts.targets, 'target')}`;
function Results({ one, edit }: { one: Workflow; edit: () => void }) {
  const app = useApp();
  const [items, setItems] = useState<WorkflowItem[] | null>(null);
  const { counts, plan } = one;
  useEffect(() => { void app.attempt(async () => setItems(await api.workflowItems(one.id))); }, [one]);
  const visible = useVisible();
  // What the operator sees here needs no alert any more.
  useEffect(() => { if (counts.unseen && visible) void app.attempt(() => api.actOnWorkflow(one.id, 'seen')); }, [counts.unseen, visible]);
  const act = (action: 'pause' | 'resume' | 'check') => app.attempt(() => api.actOnWorkflow(one.id, action));
  const end = () => app.confirm({
    title: t`Delete the workflow of ${one.name}?`, about: t`It looks for no more images. The job stays, with its images, targets and your review.`, yes: t`Delete`,
    step: () => api.removeWorkflow(one.id),
  });
  const found = plan.source === 'folder' ? plan.folder ?? t`No folder` : SOURCE[plan.source];
  return (
    <section className="results">
      <div className="row wrap">
        <h2 className="cut">{one.name}</h2><span className="push" />
        <button className="main" disabled={!app.images.some((i) => i.group_id === one.id)} onClick={() => app.review('gallery', one.id)}>{t`Review`}</button>
        {one.state === 'active' ? <button onClick={() => act('pause')}>{t`Pause`}</button> : one.state === 'paused' && <button onClick={() => act('resume')}>{t`Resume`}</button>}
        <button disabled={one.looking || one.state === 'paused'} onClick={() => act('check')}>{t`Check now`}</button>
        <button onClick={edit}>{t`Edit`}</button>
        <button className="bad" onClick={end}>{t`Delete the workflow`}</button>
      </div>
      <Flow plan={plan} now={one.looking ? 'source' : items?.some((i) => i.state === 'searching') ? 'searching' : items?.some((i) => i.state === 'registering') ? 'registering' : undefined} />
      <p className={`cut ${one.problem ? 'wrong' : 'soft'}`} title={one.problem ?? found}>{one.problem ?? when(one)}</p>
      <dl className="tally">
        <div><dd>{counts.done.toLocaleString('en')}</dd><dt>{t`images searched`}</dt></div>
        <div><dd>{counts.targets.toLocaleString('en')}</dd><dt>{t`targets found`}</dt></div>
        <div><dd>{counts.waiting.toLocaleString('en')}</dd><dt>{t`under way`}</dt></div>
        <div><dd>{counts.failed.toLocaleString('en')}</dd><dt>{t`failed`}</dt></div>
        <div><dd>{counts.skipped.toLocaleString('en')}</dd><dt>{t`left out`}</dt></div>
      </dl>
      <Pages items={items ?? []} height={3.6} empty={items ? (one.state === 'active' ? t`Nothing new yet. Results appear here by themselves.` : t`No images were found.`) : ''}>
        {(item) => <Found key={item.key} item={item} />}
      </Pages>
    </section>
  );
}

/** A time between looks, in its largest whole unit. */
const every = (minutes: number) => (minutes % 1440 === 0 ? many(minutes / 1440, 'day') : minutes % 60 === 0 ? many(minutes / 60, 'hour') : many(minutes, 'minute'));

/** When it looks again, and until when. */
function when(one: Workflow): string {
  if (one.looking) return t`Looking for new images now…`;
  if (one.state === 'paused') return t`Paused. It looks for nothing until you press Resume.`;
  const last = one.looked_utc ? t`Last look ${time(one.looked_utc)} UTC.` : '';
  if (one.state === 'ended') return last;
  if (one.plan.mode === 'history') return last;
  const until = one.plan.until ? t`Until ${time(one.plan.until)} UTC.` : t`Without an end.`;
  return `${last} ${one.next_utc ? t`Next look ${time(one.next_utc)} UTC, then every ${every(one.plan.minutes)}.` : ''} ${until}`;
}

function Found({ item }: { item: WorkflowItem }) {
  const app = useApp();
  const { sign, name, look } = ITEM[item.state];
  const image = app.images.find((i) => i.id === item.image_id);
  const job = image && app.jobOf(image.id);
  const download = item.state === 'fetching' ? app.now.downloads.find((d) => d.id === item.key) : undefined;
  const about = [
    item.covered !== null && t`${Math.round(item.covered * 100)}% of area`, item.cloud !== null && t`${Math.round(item.cloud)}% cloud`, item.note,
  ].filter(Boolean).join(' · ');
  return (
    <div className="item" data-state={look}>
      <span aria-hidden="true">{sign}</span>
      <div className="name" title={item.note ?? item.name}>
        <div className="cut">{item.satellite && item.time_utc ? `${SATELLITE[item.satellite]}, ${time(item.time_utc)} UTC` : leftToRight(item.name)}</div>
        <span className="soft cut">{about || (item.satellite ? leftToRight(item.name) : name)}</span>
        {item.state === 'searching' && <Bar job={job} />}
        {download && <div className="bar"><i style={{ width: `${download.progress * 100}%` }} /></div>}
      </div>
      <div className="row">
        <span className="state">{item.state === 'done' ? many(item.targets, 'target') : name}</span>
        {image && ['done', 'searching', 'failed'].includes(item.state) && <button onClick={() => app.show(image.id)}>{t`Show`}</button>}
      </div>
    </div>
  );
}

