// A new workflow for a job, or another plan for an old one: mode, images, process, timing and alerts.
import { useEffect, useState, type ReactNode } from 'react';
import { api, type Polygon, type RegistrationOptions, type Workflow, type WorkflowPlan } from './api';
import { AreaMap } from './area-map';
import { BELL, Flow, GEO, MODE, SCREEN, SOURCE, type Mode } from './flow';
import { Icon } from './icon';
import { RegistrationChoice, usual } from './registration';
import { useApp } from './state';
import { leftToRight, many, t } from './language';

const UNITS = [[1, t`minutes`], [60, t`hours`], [1440, t`days`]] as const;
const LEAST_ONLINE = 15; // minutes, as in the service

const day = (ahead: number) => new Date(Date.now() + ahead * 864e5).toISOString().slice(0, 16);
const NEW: WorkflowPlan = {
  mode: 'monitor', source: 'online', folder: null, existing: false, area: null, inside_only: true, radar: true, optical: true, most_cloud: 40,
  least_cover: 50, start: null, until: null, minutes: 360, georegister: false, georegister_options: null, notify: 'alert', copy_to_library: false,
};

const STEPS = [t`Mode`, t`Images`, t`Process`, t`Timing and alerts`];

/** `to` is a job that has no workflow yet. */
export function Editor({ old, to, dark, close }: { old: Workflow | null; to?: string; dark: boolean; close: (id?: string) => void }) {
  const app = useApp();
  const free = app.groups.filter((g) => !app.workflows.some((w) => w.id === g.id));
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState<WorkflowPlan>(() => old?.plan ?? { ...NEW, source: app.status?.air_gapped ? 'folder' : 'online', area: app.area });
  const [name, setName] = useState('');
  const [group, setGroup] = useState(to ?? '');
  const [busy, setBusy] = useState(false);
  const change = (next: Partial<WorkflowPlan>) => setPlan((now) => ({ ...now, ...next }));
  const online = plan.source === 'online', files = plan.source === 'folder';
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
    files && !plan.folder ? t`Choose a folder` : online && !plan.area ? t`Draw the area` : !plan.radar && !plan.optical ? t`Choose radar or optical` : past && online && !plan.start ? t`Choose the dates` : '',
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
        <h2 className="cut">{old ? t`Workflow of ${old.name}` : t`New job`}</h2><span className="push" /><div className="wide"><Flow plan={plan} now={['source', 'source', 'searching', 'notify'][step]} /></div>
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
        {(last || old) && <button className="main" disabled={busy || missing.some(Boolean)} title={missing.find(Boolean)} onClick={save}>{old ? t`Save` : t`Start the job`}</button>}
      </div>
    </div>
  );
}

interface Part { plan: WorkflowPlan; change: (next: Partial<WorkflowPlan>) => void }

/** Where the images come from and which ones are wanted. The area is drawn on the map beside it. */
function Images({ plan, change, dark }: Part & { dark: boolean }) {
  const app = useApp();
  const online = plan.source === 'online', files = plan.source === 'folder';
  const past = plan.mode === 'history' || plan.mode === 'hybrid';
  const [found, setFound] = useState('');
  const asked = JSON.stringify([plan.source, plan.area, plan.radar, plan.optical, plan.most_cloud, plan.least_cover, plan.start, plan.until]);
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
            <option value="online">{SOURCE.online}</option><option value="catalog">{SOURCE.catalog}</option><option value="folder">{t`Local archive in a folder`}</option>
          </select>
        </Field>}
        {online && app.status?.air_gapped && <p className="wrong">{t`The internet is switched off in Settings.`}</p>}
        {files && <Field name={t`Folder`}>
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
        {!files && <div className="row"><button disabled={online && (!plan.area || app.status?.air_gapped)} onClick={count}>{t`Count the images`}</button><span className="soft" role="status">{found}</span></div>}
      </div>
      <AreaMap area={plan.area as Polygon | null} set={(area) => change({ area })} optional={!online} dark={dark} />
    </div>
  );
}

const Field = ({ name, children }: { name: string; children: ReactNode }) => <div className="field"><span>{name}</span><div className="row">{children}</div></div>;
const Moment = ({ name, value, set }: { name: string; value?: string | null; set: (value: string | null) => void }) => (
  <input type="datetime-local" aria-label={name} value={value ? value.slice(0, 16) : ''} onChange={(e) => set(e.target.value ? `${e.target.value}:00Z` : null)} />
);

/** What happens to each image. */
function Process({ plan, change }: Part) {
  const app = useApp();
  const why = app.status?.georegistration;
  // What was saved is shown as it is, also if its map was removed since.
  const options = plan.georegister_options ? { heights: null, target_m: 30, ...plan.georegister_options } as RegistrationOptions : usual(app.sources);
  return (
    <div className="process">
      <div className={`block${plan.georegister ? ' on' : ''}`}>
        <Icon path={GEO} />
        <label><b>{t`Geo-registration`}</b><input type="checkbox" className="switch push" role="switch" disabled={!!why && !plan.georegister} checked={plan.georegister} onChange={(e) => change({ georegister: e.target.checked, georegister_options: options && { ...options } })} /></label>
        <span className="soft">{why || t`Corrects the place of each image before the search. If it does not work for an image, the image is searched as it is, and the result says so.`}</span>
        {plan.georegister && options && <RegistrationChoice value={options} onChange={(value) => change({ georegister_options: { ...value } })} />}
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
        {plan.source === 'folder' && !app.status?.catalog_folder && <label><input type="checkbox" checked={plan.copy_to_library} onChange={(e) => change({ copy_to_library: e.target.checked })} />{t`Copy the images into the library`}</label>}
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
