// The left side of Review: the jobs, then the images of the one that was chosen, and the online search.
import { type RefObject } from 'react';
import { api, jobRequest, type Algorithm, type Group, type Image, type Workflow } from './api';
import { JobTools, useGroupChoice } from './groups';
import { Bar, imageName, stateText } from './jobs';
import { type MapHandle } from './map';
import { SearchPanel } from './online';
import { Pages } from './pages';
import { useRegistrationFirst } from './registration';
import { useApp } from './state';
import { SATELLITE, time } from './text';
import { many, rtl, t } from './language';

/** Whether a run can begin: nothing is under way, and the algorithm reads this satellite. */
const canStart = (image: Image, algorithm: Algorithm | null) => !!algorithm?.satellites.includes(image.satellite) && (image.state === 'new' || image.state === 'reviewed' || image.state === 'needs_review' || image.state === 'stopped' || image.state === 'failed');

export function Panel({ map, fresh }: { map: RefObject<MapHandle | null>; fresh: Set<string> }) {
  const app = useApp();
  const online = app.status?.air_gapped === false;
  // What is found is shown on the map, so the gallery has the library beside it.
  const searching = online && app.search.open && app.view === 'map';
  return (
    <section className={`side${online ? ' tabbed' : ''}`} aria-label={t`Jobs and images`}>
      {online && (
        <div className="row tabs">
          <button aria-pressed={!searching} onClick={() => app.setSearch({ open: false })}>{t`Library`}</button>
          <button aria-pressed={searching} onClick={() => { app.setSearch({ open: true }); app.review('map'); }}>{t`Search online`}{app.now.downloads.length ? ` (${app.now.downloads.length})` : ''}</button>
        </div>
      )}
      {searching ? <SearchPanel draw={() => map.current?.drawArea()} show={(area) => map.current?.showArea(area)} />
        : <>{app.groups.length > 0 && app.jobId === null ? <Jobs /> : <Images fresh={fresh} />}<Begin /></>}
    </section>
  );
}

/** Every job on one line. Pressing one opens its images. */
function Jobs() {
  const app = useApp();
  const loose = app.images.filter((i) => !i.group_id);
  const jobs: (Group | null)[] = loose.length ? [...app.groups, null] : app.groups;
  const open = app.images.find((i) => i.id === app.imageId);
  const at = open ? jobs.findIndex((j) => (j?.id ?? null) === open.group_id) : -1;
  return (
    <>
      <div className="row"><h2>{t`Jobs`}</h2><span className="push" /><button onClick={app.add}>{t`Add`}</button></div>
      <Pages items={jobs} height={3.6} mark={open?.group_id ?? ''} at={at} empty="">
        {(job) => <JobRow key={job?.id ?? ''} job={job} images={job ? app.images.filter((i) => i.group_id === job.id) : loose} chosen={jobs[at] === job} />}
      </Pages>
    </>
  );
}

function JobRow({ job, images, chosen }: { job: Group | null; images: Image[]; chosen: boolean }) {
  const app = useApp();
  const name = job?.name ?? t`Not in a job`;
  const workflow = app.workflows.find((w) => w.id === job?.id);
  const waiting = images.reduce((sum, i) => sum + i.to_review, 0);
  return (
    <div className="item" aria-selected={chosen}>
      <Tick images={images} label={t`Choose the images of ${name}`} />
      <button className="name" title={name} onClick={() => app.setJob(job?.id ?? '')}>
        <div className="cut">{name}</div>
        <span className="soft cut">{many(images.length, 'image')}{waiting ? `, ${t`${waiting} to review`}` : ''}</span>
      </button>
      {workflow && <span className="state">{workflow.counts.unseen > 0 ? <i className="new">{t`${workflow.counts.unseen} new`}</i> : workflow.state === 'active' ? <Live /> : null}</span>}
    </div>
  );
}

/** The mark of a job that looks for new images by itself. */
const Live = () => <svg className="live" viewBox="0 0 24 24" role="img" aria-label={t`Looks for new images by itself`}><path d="M12 12h.01M8.500 15.500a5 5 0 0 1 0-7M15.500 8.500a5 5 0 0 1 0 7M5.600 18.400a9 9 0 0 1 0-12.800M18.400 5.600a9 9 0 0 1 0 12.800" /></svg>;

type Entry = Image | 'all';

function Images({ fresh }: { fresh: Set<string> }) {
  const app = useApp();
  const images = app.jobImages;
  const inJob = app.jobId !== null;
  const job = app.groups.find((g) => g.id === app.jobId);
  const workflow = app.workflows.find((w) => w.id === app.jobId);
  const items: Entry[] = inJob && images.length > 1 ? ['all', ...images] : images;
  const whole = app.view === 'gallery' ? !app.single : !app.imageId;
  const chosen = (item: Entry) => (item === 'all' ? whole : !whole && item.id === app.imageId);
  return (
    <>
      <div className="head">
        <div className="row">
          {!inJob && <Tick images={images} label={t`Choose all images that can start`} />}
          {inJob ? <button className="plain" onClick={() => app.setJob(null)}>{rtl ? '›' : '‹'} {t`All jobs`}</button> : <h2>{t`Images`}</h2>}
          <span className="push" />{job && <JobTools job={job} images={images} />}<button onClick={app.add}>{t`Add`}</button>
        </div>
        {inJob && <div className="row"><Tick images={images} label={t`Choose all images that can start`} /><h3 className="cut" title={job?.name}>{job?.name ?? t`Not in a job`}</h3></div>}
        {workflow && <Progress one={workflow} />}
      </div>
      <Pages items={items} height={3.6} mark={app.imageId} at={items.findIndex((i) => i !== 'all' && i.id === app.imageId)}
        empty={workflow?.state === 'active' ? t`No images yet. They appear here by themselves.` : inJob ? t`No images in this job yet.` : t`No images yet. Press Add, or drop them in the window.`}>
        {(item) => item === 'all' ? (
          <div className="item whole" key="all" aria-selected={chosen(item)}>
            <button className="name" onClick={() => app.pick(null)}><div className="cut">{t`All images of the job`}</div><span className="soft cut">{many(images.length, 'image')}, {many(images.reduce((sum, i) => sum + i.targets, 0), 'target')}</span></button>
          </div>
        ) : <Row key={item.id} image={item} chosen={chosen(item)} fresh={fresh.has(item.id)} />}
      </Pages>
    </>
  );
}

/** What the workflow of the open job does now. */
function Progress({ one }: { one: Workflow }) {
  const app = useApp();
  const { waiting, failed } = one.counts;
  const images = [waiting > 0 && t`${many(waiting, 'image')} under way`, failed > 0 && t`${failed} failed`].filter(Boolean).join(', ');
  const now = one.problem && one.state === 'active' ? one.problem
    : one.looking ? t`Looking for new images now…`
    : one.state === 'paused' ? t`The workflow is paused`
    : one.state === 'ended' ? t`The workflow has finished`
    : one.next_utc ? t`Next look ${one.next_utc.slice(5, 16).replace('T', ' ')} UTC` : t`Looks for new images by itself`;
  return (
    <div className="row progress">
      {one.state === 'active' && <Live />}
      <div><span className={`two-lines ${one.problem && one.state === 'active' ? 'wrong' : ''}`} title={now}>{now}</span>
        {images && <span className="soft cut" title={images}>{images}</span>}</div>
      <button className="push" title={t`Shows the workflow of this job`} onClick={() => app.openJob(one.id)}>{t`Workflow`}</button>
    </div>
  );
}

function Row({ image, chosen, fresh }: { image: Image; chosen: boolean; fresh: boolean }) {
  const app = useApp();
  const job = app.jobOf(image.id);
  return (
    <div className="item" data-state={image.state} aria-selected={chosen}>
      <input type="checkbox" aria-label={t`Choose ${imageName(image)}`} checked={app.ticked.has(image.id)} disabled={!canStart(image, app.algorithm)}
        onChange={(e) => app.tick([image.id], e.target.checked)} />
      <button className="name" title={image.name} onClick={() => app.pick(image.id)}>
        <div className="cut">{SATELLITE[image.satellite]}{fresh && <> <i className="new">{t`new`}</i></>}</div>
        <span className="soft cut">{time(image.time_utc)}</span>
        <Bar job={job} />
      </button>
      <span className="state">{stateText(image, job)}</span>
    </div>
  );
}

/** Ticks all these images that can start, or none. */
function Tick({ images, label }: { images: Image[]; label: string }) {
  const app = useApp();
  const free = images.filter((i) => canStart(i, app.algorithm)).map((i) => i.id);
  const all = free.length > 0 && free.every((id) => app.ticked.has(id));
  return <input type="checkbox" aria-label={label} checked={all} disabled={!free.length} onChange={() => app.tick(free, !all)} />;
}

/** Starts the search for targets in the ticked images. */
function Begin() {
  const app = useApp();
  const into = useGroupChoice();
  const first = useRegistrationFirst();
  const start = async () => {
    const ids = [...app.ticked];
    const run = jobRequest(ids, app.area, app.earlier, into.choice);
    if (await app.attempt(() => (first.options ? api.register({ image_ids: ids, options: first.options, run }) : api.startJobs(run)))) {
      app.say(first.options ? t`${many(ids.length, 'image')} will be geo-registered, and then searched.` : t`${many(ids.length, 'image')} added to the queue.`);
      app.tick(ids, false);
      into.clear();
    }
  };
  return (
    <div className="begin">
      {app.area && <div className="row"><span>{t`Only inside the drawn area`}</span><button className="plain" onClick={() => app.setArea(null)}>{t`Whole image`}</button></div>}
      {app.ticked.size > 0 && first.field}
      {app.ticked.size > 0 && into.field}
      <button className="main" disabled={!app.ticked.size || into.unnamed} onClick={start}>
        {app.ticked.size ? t`Find targets in ${many(app.ticked.size, 'image')}` : t`Tick images to start`}
      </button>
    </div>
  );
}
