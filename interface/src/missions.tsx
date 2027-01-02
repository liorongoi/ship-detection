// Jobs that work by themselves: where their images come from, what follows, and what came of it.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { api, type FoundImage, type Polygon, type Workflow, type WorkflowItem, type WorkflowPlan } from './api';
import { Bar } from './jobs';
import { Chart } from './chart';
import { Pages } from './pages';
import { useApp } from './state';
import { SATELLITE, time } from './text';
import { leftToRight, many, t } from './language';

type Mode = WorkflowPlan['mode'];
const MODE: Record<Mode, { name: string; about: string; icon: string }> = {
  folder: { name: t`Watch a folder`, about: t`Every new image in the folder is searched`, icon: 'M3 6h6l2 2h10v11H3zM12 11v5M9.5 13.5h5' },
  monitor: { name: t`Watch an archive`, about: t`New images of your area, from now on`, icon: 'M12 3a9 9 0 1 0 9 9M12 8a4 4 0 1 0 4 4M12 12l7-7' },
  history: { name: t`Search the past`, about: t`Images an archive already has, once`, icon: 'M4 5v5h5M4.5 10a8 8 0 1 1-.5 4M12 8v4l3 2' },
  hybrid: { name: t`Past and future`, about: t`First the past, then every new image`, icon: 'M4 6v4h4M4.5 10a8 8 0 0 1 14-3M12 8v4l3 2M20 18v-4h-4M19.5 14a8 8 0 0 1-14 3' },
};
const STATE: Record<Workflow['state'], { name: string; look: string }> = {
  active: { name: t`Active`, look: 'running' }, paused: { name: t`paused`, look: 'paused' }, ended: { name: t`Finished`, look: 'reviewed' },
};
const ITEM: Record<WorkflowItem['state'], { name: string; sign: string; look: string }> = {
  arriving: { name: t`Being copied`, sign: '…', look: 'queued' }, found: { name: t`Waiting`, sign: '…', look: 'queued' },
  fetching: { name: t`Downloading`, sign: '↓', look: 'running' }, ready: { name: t`Waiting`, sign: '…', look: 'queued' },
  registering: { name: t`Geo-registration`, sign: '▶', look: 'running' }, searching: { name: t`Searching`, sign: '▶', look: 'running' },
  done: { name: t`Done`, sign: '✓', look: 'reviewed' }, failed: { name: t`Failed`, sign: '!', look: 'failed' }, skipped: { name: t`Left out`, sign: '–', look: 'none' },
};
const UNITS = [[1, t`minutes`], [60, t`hours`], [1440, t`days`]] as const;
const LEAST_ONLINE = 15; // minutes, as in the service

const day = (ahead: number) => new Date(Date.now() + ahead * 864e5).toISOString().slice(0, 16);
const NEW: WorkflowPlan = {
  mode: 'monitor', source: 'online', folder: null, existing: false, area: null, inside_only: true, radar: true, optical: true, most_cloud: 40,
  least_cover: 50, start: null, until: null, minutes: 360, georegister: false, georegister_options: null, notify: 'alert', copy_to_library: false,
};

export function Missions({ dark }: { dark: boolean }) {
  const app = useApp();
  const [editing, edit] = useState<Workflow | 'new' | null>(null);
  const chosen = app.workflows.find((w) => w.id === app.missionId) ?? app.workflows[0];
  if (editing) {
    return <Editor key={editing === 'new' ? 'new' : editing.id} old={editing === 'new' ? null : editing} dark={dark} close={(id) => { edit(null); if (id) app.openMission(id); }} />;
  }
  return (
    <div className="map missions">
      <section className="side">
        <div className="row"><h2>{t`Missions`}</h2><span className="push" /><button className="main" onClick={() => edit('new')}>{t`New mission`}</button></div>
        <Pages items={app.workflows} height={4.9} mark={chosen?.id} at={app.workflows.findIndex((w) => w === chosen)} empty={t`No missions yet.`}>
          {(one) => (
            <div className="item" key={one.id} data-state={STATE[one.state].look} aria-selected={one === chosen}>
              <Icon path={MODE[one.plan.mode].icon} />
              <button className="name" onClick={() => app.openMission(one.id)}>
                <div className="cut">{one.name}</div>
                <span className="soft cut">{MODE[one.plan.mode].name}</span>
                <span className="soft cut">{resultLine(one)}</span>
              </button>
              <span className="state two">{one.problem && one.state === 'active' ? <b className="wrong">{t`Problem`}</b> : STATE[one.state].name}{one.counts.unseen > 0 && <><br /><i className="new">{t`${one.counts.unseen} new`}</i></>}</span>
            </div>
          )}
        </Pages>
      </section>
      {chosen ? <Results key={chosen.id} one={chosen} edit={() => edit(chosen)} /> : (
        <section className="results start">
          <div>
            <h2>{t`Let a job work by itself`}</h2>
            <p>{t`A mission looks for new images, searches each one for targets, and tells you when there are results.`}</p>
          </div>
          <div className="modes">{(Object.keys(MODE) as Mode[]).map((mode) => <div key={mode}><Icon path={MODE[mode].icon} /><b>{MODE[mode].name}</b><span>{MODE[mode].about}</span></div>)}</div>
          <button className="main" onClick={() => edit('new')}>{t`New mission`}</button>
        </section>
      )}
    </div>
  );
}

const resultLine = (one: Workflow) => `${many(one.counts.done, 'image')}, ${many(one.counts.targets, 'target')}`;
export const Icon = ({ path }: { path: string }) => <svg className="sign" viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>;

/** What the workflow does, in one line of steps. */
function Flow({ plan, now }: { plan: WorkflowPlan; now?: string }) {
  const app = useApp();
  const source = plan.source === 'online' ? t`Online archive` : plan.mode === 'folder' ? t`Folder` : t`Local archive`;
  const steps = [
    { id: 'source', name: source, icon: MODE[plan.mode].icon },
    ...(plan.georegister ? [{ id: 'registering', name: t`Geo-registration`, icon: GEO }] : []),
    { id: 'searching', name: app.algorithm?.title ?? t`Find targets`, icon: 'M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12M14.5 14.500L20 20' },
    { id: 'notify', name: plan.notify === 'alert' ? t`Alert` : t`Results open`, icon: plan.notify === 'alert' ? BELL : SCREEN },
  ];
  return <ol className="flow" aria-label={t`Steps of the workflow`}>{steps.map((step) => <li key={step.id} aria-current={step.id === now ? 'step' : undefined}><Icon path={step.icon} /><span className="cut">{step.name}</span></li>)}</ol>;
}
const GEO = 'M12 21s7-6.2 7-11a7 7 0 0 0-14 0c0 4.8 7 11 7 11M12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5';
const BELL = 'M6 17V11a6 6 0 0 1 12 0v6l2 2H4zM10 21h4';
const SCREEN = 'M3 5h18v12H3zM8 21h8M12 17v4';

function Results({ one, edit }: { one: Workflow; edit: () => void }) {
  const app = useApp();
  const [items, setItems] = useState<WorkflowItem[] | null>(null);
  const { counts, plan } = one;
  useEffect(() => { void app.attempt(async () => setItems(await api.workflowItems(one.id))); }, [one]);
  // What the operator sees here needs no alert any more.
  useEffect(() => { if (counts.unseen && document.visibilityState === 'visible') void app.attempt(() => api.actOnWorkflow(one.id, 'seen')); }, [counts.unseen]);
  const act = (action: 'pause' | 'resume' | 'check') => app.attempt(() => api.actOnWorkflow(one.id, action));
  const remove = () => app.confirm({
    title: t`Delete the workflow of ${one.name}?`, about: t`It looks for no more images. The job stays, with its images, targets and your review.`, yes: t`Delete`,
    step: () => api.removeWorkflow(one.id),
  });
  const found = one.plan.source === 'folder' ? plan.folder ?? t`No folder` : t`Online archive`;
  return (
    <section className="results">
      <div className="row wrap">
        <h2 className="cut">{one.name}</h2><span className="push" />
        {one.state === 'active' ? <button onClick={() => act('pause')}>{t`Pause`}</button> : one.state === 'paused' && <button className="main" onClick={() => act('resume')}>{t`Resume`}</button>}
        <button disabled={one.looking || one.state === 'paused'} onClick={() => act('check')}>{t`Check now`}</button>
        <button onClick={edit}>{t`Edit`}</button>
        <button className="bad" onClick={remove}>{t`Delete`}</button>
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

// ---- a new workflow, or another plan for an old one ----

const STEPS = [t`Mode`, t`Images`, t`Process`, t`Timing and alerts`];

function Editor({ old, dark, close }: { old: Workflow | null; dark: boolean; close: (id?: string) => void }) {
  const app = useApp();
  const free = app.groups.filter((g) => !app.workflows.some((w) => w.id === g.id));
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState<WorkflowPlan>(() => old?.plan ?? { ...NEW, source: app.status?.air_gapped ? 'folder' : 'online', area: app.area });
  const [name, setName] = useState('');
  const [group, setGroup] = useState('');
  const [busy, setBusy] = useState(false);
  const change = (next: Partial<WorkflowPlan>) => setPlan((now) => ({ ...now, ...next }));
  const online = plan.source === 'online';
  const past = plan.mode === 'history' || plan.mode === 'hybrid';
  const choose = (mode: Mode) => change({
    mode, source: mode === 'folder' ? 'folder' : plan.mode === 'folder' && !app.status?.air_gapped ? 'online' : plan.source,
    minutes: mode === 'folder' ? 5 : plan.mode === 'folder' ? 360 : plan.minutes,
    start: mode === 'history' || mode === 'hybrid' ? plan.start ?? day(-30) : null, until: mode === 'history' ? plan.until ?? day(0) : plan.mode === 'history' ? null : plan.until,
    area: mode === 'folder' ? plan.area : plan.area ?? app.area,
  });
  /** What is still missing in each step. */
  const missing = [
    !old && !group && !name.trim() ? t`Give the job a name` : '',
    !online && !plan.folder ? t`Choose a folder` : online && !plan.area ? t`Draw the area` : !plan.radar && !plan.optical ? t`Choose radar or optical` : past && online && !plan.start ? t`Choose the dates` : '',
    '',
    online && plan.mode !== 'history' && plan.minutes < LEAST_ONLINE ? t`At least ${LEAST_ONLINE} minutes` : '',
  ];
  const last = step === STEPS.length - 1;
  const save = async () => {
    setBusy(true);
    if (plan.notify === 'alert' && 'Notification' in window && Notification.permission === 'default') void Notification.requestPermission();
    let id = old?.id;
    const done = await app.attempt(async () => { id = (old ? await api.changeWorkflow(old.id, plan) : await api.addWorkflow(group ? { id: group } : { name }, plan)).id; });
    setBusy(false);
    if (done) close(id);
  };
  return (
    <div className="editor">
      <div className="row">
        <h2 className="cut">{old ? t`Workflow of ${old.name}` : t`New mission`}</h2><span className="push" /><div className="wide"><Flow plan={plan} now={['source', 'source', 'searching', 'notify'][step]} /></div>
      </div>
      <div className="steps" role="tablist">{STEPS.map((title, i) => (
        <button key={title} role="tab" aria-selected={step === i} onClick={() => setStep(i)}><i aria-hidden="true">{missing[i] || i >= step && !old ? i + 1 : '✓'}</i>{title}</button>
      ))}</div>
      <div className="step" role="tabpanel">
        {step === 0 && <>
          {!old && <div className="columns naming">
            <label>{t`Job`}<select value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="">{t`New job…`}</option>{free.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
            </select></label>
            {!group && <label>{t`Name of the job`}<input autoFocus maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder={t`Such as: Haifa port, daily`} /></label>}
          </div>}
          <div className="modes" role="radiogroup" aria-label={t`Mode`}>{(Object.keys(MODE) as Mode[]).map((mode) => (
            <button key={mode} role="radio" aria-checked={plan.mode === mode} onClick={() => choose(mode)}><Icon path={MODE[mode].icon} /><b>{MODE[mode].name}</b><span>{MODE[mode].about}</span></button>
          ))}</div>
        </>}
        {step === 1 && <Images plan={plan} change={change} dark={dark} />}
        {step === 2 && <Process plan={plan} change={change} />}
        {step === 3 && <Timing plan={plan} change={change} />}
      </div>
      <div className="row">
        <button onClick={() => close()}>{t`Cancel`}</button><span className="push" />
        {missing[step] && <span className="soft">{missing[step]}</span>}
        <button disabled={step === 0} onClick={() => setStep(step - 1)}>{t`‹ Back`}</button>
        {!last && <button className={old ? '' : 'main'} disabled={!!missing[step]} onClick={() => setStep(step + 1)}>{t`Next ›`}</button>}
        {(last || old) && <button className="main" disabled={busy || missing.some(Boolean)} title={missing.find(Boolean)} onClick={save}>{old ? t`Save` : t`Start the mission`}</button>}
      </div>
    </div>
  );
}

interface Part { plan: WorkflowPlan; change: (next: Partial<WorkflowPlan>) => void }

/** Where the images come from and which ones are wanted. The area is drawn on the map beside it. */
function Images({ plan, change, dark }: Part & { dark: boolean }) {
  const app = useApp();
  const online = plan.source === 'online';
  const past = plan.mode === 'history' || plan.mode === 'hybrid';
  const [found, setFound] = useState('');
  const asked = JSON.stringify([plan.area, plan.radar, plan.optical, plan.most_cloud, plan.least_cover, plan.start, plan.until]);
  useEffect(() => setFound(''), [asked]);
  const count = async () => {
    setFound(t`Searching…`);
    if (!await app.attempt(async () => {
      const { images } = await api.previewWorkflow(plan);
      setFound(past ? t`${many(images, 'image')} fit now` : t`${many(images, 'image')} in the last 30 days`);
    })) setFound('');
  };
  const folder = () => app.attempt(async () => { const [path] = await api.choose('folder'); if (path) change({ folder: path }); });
  const full = plan.least_cover === 100;
  const kind = (key: 'radar' | 'optical', name: string) => <label><input type="checkbox" checked={plan[key]} onChange={(e) => change({ [key]: e.target.checked })} />{name}</label>;
  return (
    <div className="picking">
      <div className="fields">
        {plan.mode !== 'folder' && <Field name={t`Source`}>
          <select aria-label={t`Source`} value={plan.source} onChange={(e) => change({ source: e.target.value as WorkflowPlan['source'] })}>
            <option value="online">{t`Online archive`}</option><option value="folder">{t`Local archive in a folder`}</option>
          </select>
        </Field>}
        {online && app.status?.air_gapped && <p className="wrong">{t`The internet is switched off in Settings.`}</p>}
        {!online && <Field name={t`Folder`}>
          <button className="cut" title={plan.folder ?? undefined} onClick={folder}>{plan.folder ? leftToRight(plan.folder) : t`Choose a folder`}</button>
        </Field>}
        {plan.mode === 'folder' && <label><input type="checkbox" checked={plan.existing} onChange={(e) => change({ existing: e.target.checked })} />{t`Also search what is there already`}</label>}
        {past && <Field name={t`From, UTC`}><Moment name={t`From, UTC`} value={plan.start} set={(start) => change({ start })} /></Field>}
        {plan.mode === 'history' && <Field name={t`To, UTC`}><Moment name={t`To, UTC`} value={plan.until} set={(until) => change({ until })} /></Field>}
        <Field name={t`Kind`}>{kind('radar', t`Radar (SAR)`)}{kind('optical', t`Optical (EO)`)}</Field>
        {plan.optical && <Field name={t`Cloud up to ${plan.most_cloud}%`}><input type="range" min="0" max="100" step="5" value={plan.most_cloud} aria-label={t`Most cloud`} onChange={(e) => change({ most_cloud: Number(e.target.value) })} /></Field>}
        {plan.area && <>
          <Field name={t`Covers the area`}>
            <select aria-label={t`Covers the area`} value={full ? 'full' : 'part'} onChange={(e) => change({ least_cover: e.target.value === 'full' ? 100 : 50 })}>
              <option value="full">{t`Fully`}</option><option value="part">{t`In part`}</option>
            </select>
          </Field>
          {!full && <Field name={t`At least ${plan.least_cover}%`}><input type="range" min="1" max="99" value={plan.least_cover} aria-label={t`Least share of the area`} onChange={(e) => change({ least_cover: Number(e.target.value) })} /></Field>}
        </>}
        {online && <div className="row"><button disabled={!plan.area || app.status?.air_gapped} onClick={count}>{t`Count the images`}</button><span className="soft" role="status">{found}</span></div>}
      </div>
      <AreaMap area={plan.area as Polygon | null} set={(area) => change({ area })} optional={!online} dark={dark} />
    </div>
  );
}

const Field = ({ name, children }: { name: string; children: ReactNode }) => <div className="field"><span>{name}</span><div className="row">{children}</div></div>;
const Moment = ({ name, value, set }: { name: string; value?: string | null; set: (value: string | null) => void }) => (
  <input type="datetime-local" aria-label={name} value={value ? value.slice(0, 16) : ''} onChange={(e) => set(e.target.value ? `${e.target.value}:00Z` : null)} />
);

/** Outlines to show along with the area, and what to do when one is pressed. */
export interface Outlines { images: Pick<FoundImage, 'id' | 'footprint'>[]; ticked: Set<string>; pointed: string | null; point: (id: string) => void }

/** A map only for drawing the area, and for the outlines of what was found there. */
export function AreaMap({ area, set, optional, dark, outlines }: { area: Polygon | null; set: (area: Polygon | null) => void; optional: boolean; dark: boolean; outlines?: Outlines }) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  const [drawing, draw] = useState(!area && !outlines);
  const heard = useRef({ set, outlines });
  heard.current = { set, outlines };
  useEffect(() => {
    const none = () => undefined;
    const made = new Chart(host.current!, dark ? 'dark' : 'light', { target: none, ais: none, image: none, found: (id) => heard.current.outlines?.point(id), line: none, outline: none, moved: none, area: (drawn) => { heard.current.set(drawn); draw(false); } });
    if (area) made.showArea(area);
    setChart(made);
    return () => made.close();
  }, [dark]);
  useEffect(() => chart?.setTool(drawing ? 'area' : 'move', area), [chart, drawing, area]);
  useEffect(() => { if (outlines) chart?.setFound(outlines.images, outlines.ticked, outlines.pointed); }, [chart, outlines?.images, outlines?.ticked, outlines?.pointed]);
  const any = !!outlines?.images.length;
  useEffect(() => { if (any && !area) chart?.showAll(outlines!.images); }, [chart, any]);
  useEffect(() => {
    const pointed = outlines?.images.find((i) => i.id === outlines.pointed);
    if (pointed) chart?.revealOutline(pointed);
  }, [chart, outlines?.pointed]);
  const load = () => app.attempt(async () => {
    const [path] = await api.choose('area');
    if (!path) return;
    const loaded = (await api.loadArea(path)).area as unknown as Polygon;
    set(loaded); draw(false); chart?.showArea(loaded);
  });
  return (
    <div className="stage">
      <div className="chart" ref={host} role="application" aria-label={t`Map. Arrow keys move, plus and minus zoom.`} />
      <div className="tools">
        <button aria-pressed={!drawing} onClick={() => draw(false)}>{t`Move`}</button>
        <button aria-pressed={drawing} onClick={() => draw(true)}>{area ? t`Draw another area` : t`Draw the area`}</button>
        <button onClick={load}>{t`From a file`}</button>
        {app.area && app.area !== area && <button onClick={() => { set(app.area); draw(false); chart?.showArea(app.area!); }}>{t`From the Map screen`}</button>}
        {area && optional && <button onClick={() => set(null)}>{t`Anywhere`}</button>}
        <button aria-label={t`Zoom in`} onClick={() => chart?.zoom(1)}>+</button><button aria-label={t`Zoom out`} onClick={() => chart?.zoom(-1)}>−</button>
      </div>
      {(drawing || !outlines) && <div className="foot">{drawing ? t`Drag for a rectangle, or click corner by corner and double-click to finish.` : area ? t`Only images of this area are taken.` : t`Images of any place are taken.`}</div>}
    </div>
  );
}

/** What happens to each image. */
function Process({ plan, change }: Part) {
  const app = useApp();
  const why = app.status?.georegistration;
  return (
    <div className="process">
      <div className={`block${plan.georegister ? ' on' : ''}`}>
        <Icon path={GEO} />
        <label><b>{t`Geo-registration`}</b><input type="checkbox" className="switch push" role="switch" disabled={!!why && !plan.georegister} checked={plan.georegister} onChange={(e) => change({ georegister: e.target.checked })} /></label>
        <span className="soft">{why || t`Corrects the place of each image before the search. If it does not work for an image, the image is searched as it is, and the result says so.`}</span>
        {/* The choices of the geo-registration go here. They are kept in plan.georegister_options. */}
      </div>
      <div className="block on">
        <Icon path="M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12M14.5 14.500L20 20" />
        <b>{t`Find targets`}</b>
        <span className="soft">{app.algorithm ? t`With the algorithm ${app.algorithm.title}. Another one is chosen in Settings.` : t`No algorithm is installed`}</span>
        {plan.area && <label><input type="checkbox" checked={plan.inside_only} onChange={(e) => change({ inside_only: e.target.checked })} />{t`Only inside the area, which is faster`}</label>}
      </div>
      <div className="block on">
        <Icon path={SCREEN} />
        <b>{t`Results`}</b>
        <span className="soft">{t`The images and targets go into the job, for review, insights and the report. Each image gets its shapefile.`}</span>
        {plan.source === 'folder' && <label><input type="checkbox" checked={plan.copy_to_library} onChange={(e) => change({ copy_to_library: e.target.checked })} />{t`Copy the images into the library`}</label>}
      </div>
    </div>
  );
}

/** How often it looks, until when, and how the operator hears of it. */
function Timing({ plan, change }: Part) {
  const [unit, setUnit] = useState<number>(() => [1440, 60].find((u) => plan.minutes % u === 0) ?? 1);
  const count = Math.max(1, Math.round(plan.minutes / unit));
  const most = Math.floor(43_200 / unit);
  const set = (count: number, unit: number) => change({ minutes: Math.min(43_200, Math.max(1, Math.round(count) || 1) * unit) });
  const told = (notify: WorkflowPlan['notify'], name: string, about: string, icon: string) => (
    <button role="radio" aria-checked={plan.notify === notify} onClick={() => change({ notify })}><Icon path={icon} /><b>{name}</b><span>{about}</span></button>
  );
  return (
    <div className="timing">
      {plan.mode === 'history' ? <p>{t`It looks once, and ends when all images have been searched.`}</p> : <div className="fields across">
        <Field name={t`Look for new images every`}>
          <input type="number" className="count" min={1} max={most} value={count} aria-label={t`Time between two looks`} onChange={(e) => set(Number(e.target.value), unit)} />
          <select aria-label={t`Unit of time`} value={unit} onChange={(e) => { setUnit(Number(e.target.value)); set(count, Number(e.target.value)); }}>{UNITS.map(([u, name]) => <option key={u} value={u}>{name}</option>)}</select>
        </Field>
        <Field name={t`Ends`}>
          <select aria-label={t`Ends`} value={plan.until ? 'day' : 'never'} onChange={(e) => change({ until: e.target.value === 'day' ? `${day(30)}:00Z` : null })}>
            <option value="never">{t`Never`}</option><option value="day">{t`On a day, UTC`}</option>
          </select>
          {plan.until && <Moment name={t`Last day`} value={plan.until} set={(until) => change({ until })} />}
        </Field>
      </div>}
      <h3>{t`When there are results`}</h3>
      <div className="modes two" role="radiogroup" aria-label={t`When there are results`}>
        {told('alert', t`Pop up an alert`, t`A message appears over your work, and in Windows if you allow it. It leads to the results.`, BELL)}
        {told('screen', t`Open the results`, t`The results screen opens by itself as soon as an image is done.`, SCREEN)}
      </div>
      <p className="soft">{t`The app must be open to look for images. The browser window may be closed: it opens again when there are results.`}</p>
    </div>
  );
}

// ---- telling the operator ----

/** New results: an alert that stays until it is answered, or the results themselves. */
export function Alerts({ quiet }: { quiet: boolean }) {
  const app = useApp();
  const [later, setLater] = useState<Record<string, number>>({});
  const told = useRef<Record<string, number>>({});
  const fresh = useMemo(() => app.workflows.filter((w) => w.counts.unseen > 0), [app.workflows]);
  const here = (one: Workflow) => app.screen === 'missions' && app.missionId === one.id;
  useEffect(() => {
    for (const one of fresh) {
      const before = told.current[one.id] ?? 0;
      if (one.counts.unseen <= before || here(one)) continue;
      if (one.plan.notify === 'screen') {
        if (quiet || before) continue; // not over a question, and once until it was seen
        app.openMission(one.id);
      } else if ('Notification' in window && Notification.permission === 'granted') {
        const note = new Notification(one.name, { body: fresher(one), tag: one.id, icon: '/icon.png' });
        note.onclick = () => { window.focus(); app.openMission(one.id); };
      }
      told.current[one.id] = one.counts.unseen;
    }
    for (const id of Object.keys(told.current)) if (!fresh.some((w) => w.id === id)) delete told.current[id];
  }, [fresh, quiet]);
  // After Later it comes back only when there is more.
  const shown = fresh.filter((w) => w.plan.notify === 'alert' && !here(w) && w.counts.unseen > (later[w.id] ?? 0));
  const [first] = shown;
  if (!first) return null;
  return (
    <div className="alert" role="alert">
      <Icon path={BELL} />
      <div><b className="cut">{first.name}</b><span>{fresher(first)}</span>{shown.length > 1 && <span className="soft">{t`and ${many(shown.length - 1, 'other mission')}`}</span>}</div>
      <div className="row">
        <button onClick={() => setLater((old) => ({ ...old, [first.id]: first.counts.unseen }))}>{t`Later`}</button>
        <button className="main" onClick={() => app.openMission(first.id)}>{t`Open the results`}</button>
      </div>
    </div>
  );
}

const fresher = ({ counts }: Workflow) => t`${many(counts.unseen, 'new result')}, ${many(counts.unseen_targets, 'target')}`;
