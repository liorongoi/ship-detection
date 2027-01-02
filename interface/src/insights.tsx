// What the reviewed targets of many images tell about an area, and the questions about them.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, shared, type AreaImages, type Group, type Insights } from './api';
import { Chat, type ShownTarget, type Talking } from './chat';
import { Board } from './board';
import { useKeys } from './gallery';
import { InsightMap, RAMP, type Surface } from './insightmap';
import { imageName } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { AIS, distance, kindOf, percent, SATELLITE, sizeOf } from './text';
import { leftToRight, many, t, word } from './language';

type Topic = 'short' | 'crowding' | 'traffic' | 'standing' | 'spacing' | 'time' | 'targets' | 'odd' | 'accuracy' | 'checks';
type Finding = Insights['findings'][number];
type Bars = { name: string; value: number }[];

const TOPIC: Record<Topic, string> = {
  short: t`In short`, crowding: t`Crowding`, traffic: t`Lanes`, standing: t`Standing`, spacing: t`Spacing`, time: t`Days`, targets: t`Targets`, odd: t`Unusual`, accuracy: t`Accuracy`, checks: t`Checks`,
};
/** What the map shows first for each topic. */
const SURFACE: Partial<Record<Topic, Surface>> = { traffic: 'moving', standing: 'standing', spacing: 'moving' };
/** A small place is measured in single square kilometres, a large one in thousands. */
const ground = (found: Insights) => t`${found.per_km2.toLocaleString('en')} km²`;
const near = (metres: number) => distance(metres < 1000 ? Math.round(metres) : metres);
const SURFACES: Record<Surface, { name: string; unit: string }> = {
  all: { name: t`All targets`, unit: t`targets on AREA` },
  moving: { name: t`Moving targets`, unit: t`moving targets on AREA` },
  standing: { name: t`Standing targets`, unit: t`standing targets on AREA` },
  occupied: { name: t`How often a target is near`, unit: t`of images with a target within NEAR` },
  seen: { name: t`How often it was seen`, unit: t`images show this place` },
};
const ODD: Record<Insights['odd'][number]['why'], string> = {
  against_lane: t`Against a lane`, same_spot: t`Always at one spot`, side_by_side: t`Side by side`, alone: t`Standing alone`,
};
const PAIR: Record<Insights['accuracy']['pairs'][number]['kind'], string> = {
  'optical-optical': t`Optical to optical`, 'radar-radar': t`Radar to radar`, 'optical-radar': t`Optical to radar`,
};

// Kept while other screens are open.
/** `image` is in the area that was chosen, if its job shows several places. */
let last = { topic: 'short' as Topic, image: '', off: new Set<string>() };

export function InsightsScreen({ dark, talking }: { dark: boolean; talking: Talking }) {
  const app = useApp();
  const [areas, setAreas] = useState<AreaImages[] | null>(null);
  const [view, setView] = useState(last);
  const change = (part: Partial<typeof last>) => { last = { ...last, ...part }; setView(last); };
  const [found, setFound] = useState<Insights | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [target, setTarget] = useState<ShownTarget | null>(null); // from an answer
  const [report, setReport] = useState<{ folder: string; busy: boolean } | null>(null);
  const [saving, setSaving] = useState(false); // the report as a PDF

  useEffect(() => {
    let here = true;
    api.insightAreas().then((a) => here && setAreas(a), (e: Error) => here && setProblem(e.message));
    return () => { here = false; };
  }, [app.images, app.targets]);

  // The job that is open in Review. Its area stays the same one while new images join it.
  const its = useMemo(() => areas?.filter((a) => (app.jobId === null ? a.within === 'all' : a.within !== 'all' && (a.group_id ?? '') === app.jobId)), [areas, app.jobId]);
  const offered = app.jobId === null && !its?.length ? areas : its; // with a single job there is no area of all
  const group = offered?.find((a) => a.image_ids.includes(view.image)) ?? offered?.[0];
  // The area that is read stays, although others get more images and come before it.
  const anchor = group && (group.image_ids.includes(view.image) ? view.image : group.image_ids[0]!);
  useEffect(() => { if (anchor && anchor !== view.image) change({ image: anchor }); }, [anchor]);
  const chooseArea = (key: string) => {
    const area = areas!.find((a) => keyOf(a) === key)!;
    change({ image: area.image_ids[0]!, off: new Set() });
    app.setJob(area.within === 'all' ? null : area.group_id ?? '');
  };
  const chosen = useMemo(() => group?.image_ids.filter((id) => !view.off.has(id)) ?? [], [group, view.off]);
  const waiting = chosen.filter((id) => group!.to_review[id]);
  const ready = chosen.length - waiting.length;
  const ask = ready ? chosen.join() : '';
  const workflow = app.workflows.find((w) => w.id === app.jobId);
  const place = anchor ? `${app.jobId} ${anchor}` : '';
  const shown = useRef({ place: '', text: '' });

  useEffect(() => {
    // What is there stays until its newer version is ready, so that a job that goes on can be read.
    if (!ask || shown.current.place !== place) {
      shown.current = { place, text: '' };
      setFound(null);
      setReport(null);
    }
    setProblem('');
    if (!ask) return;
    let here = true;
    setBusy(true);
    api.insights(ask.split(','), app.area)
      .then((f) => {
        const text = JSON.stringify(f);
        if (!here || text === shown.current.text) return;
        shown.current.text = text;
        setFound(f);
        setReport(null); // it tells of the numbers before
      }, (e: Error) => { if (here) { shown.current.text = ''; setFound(null); setProblem(e.message); } })
      .finally(() => here && setBusy(false));
    return () => { here = false; setBusy(false); };
  }, [ask, ready, place, app.area, app.targets]);

  const write = async () => {
    setReport({ folder: '', busy: true });
    const done = await app.attempt(async () => setReport({ folder: (await api.writeReport(chosen, app.area)).folder, busy: false }));
    if (!done) setReport(null);
  };
  const targetsIn = (ids: string[]) => ids.reduce((sum, id) => sum + group!.to_review[id]!, 0);
  const leftOut = waiting.length ? waitingFor(many(targetsIn(waiting), 'target'), waiting.length) : t`New images of this job are added here once they are reviewed.`;
  const toReview = () => app.review('gallery', app.jobId);
  const name = report?.folder.split(/[\\/]/).pop() ?? '';
  // A tab may only be opened at once after a press, so it waits empty for the address.
  const open = () => { const tab = shared ? window.open('', '_blank') : null; return app.attempt(() => (shared ? api.fetchFile({ report: name, to_read: true }, tab) : api.openReport(name))); };
  const download = () => app.attempt(() => api.fetchFile({ report: name }));
  const savePdf = async () => {
    setSaving(true);
    await app.attempt(async () => {
      const [path] = await api.choose('new_pdf');
      if (!path) return;
      await api.savePdf(name, path);
      if (shared) await api.fetchFile({ path }); else app.say(t`Saved as ${path}`);
    });
    setSaving(false);
  };

  return (
    <div className="map insights">
      <div className="side">
        <section className="known" aria-label={t`Insights`}>
        <div className="row">
          <h2>{t`Insights`}</h2>
          {group && <button className="push" aria-pressed={choosing} onClick={() => setChoosing(!choosing)}>{choosing ? t`Done` : t`Images: ${chosen.length}`}</button>}
          {found && !choosing && !report?.folder && <button className="main" disabled={report?.busy} onClick={write}>{report?.busy ? t`Writing…` : t`Write the report`}</button>}
        </div>
        {areas && areas.length > 0 && (areas.length > 1 || areas[0]!.within === 'group') && (
          <select className="which" aria-label={t`Area`} value={group ? keyOf(group) : ''} onChange={(e) => chooseArea(e.target.value)}>
            {!group && <option value="">{app.groups.find((g) => g.id === app.jobId)?.name ?? t`Not in a job`}</option>}
            {areas.map((a) => <option key={keyOf(a)} value={keyOf(a)}>{nameOf(a, areas, app.groups)}</option>)}
          </select>
        )}
        {found && !choosing && (waiting.length > 0 || workflow?.state === 'active') && (
          <div className="row left-out">
            <span className="soft cut" title={leftOut}>{leftOut}</span>
            {waiting.length > 0 && <button className="push" onClick={toReview}>{t`Review`}</button>}
          </div>
        )}
        {found && !choosing && report?.folder && (
          <div className="row written">
            <span className="cut" title={report.folder}>{t`The report is written`}</span>
            <button className="main" onClick={open}>{t`Open the report`}</button>
            {shared && <button onClick={download}>{t`Download`}</button>}
            {app.status?.me?.makes_pdf !== false && <button disabled={saving} onClick={savePdf}>{saving ? t`Saving…` : t`Save as PDF`}</button>}
          </div>
        )}
        {areas && !group ? (
          <div className="begin">
            <p>{app.moves ? t`Here you will see where targets gather, the lanes they follow and how far apart they keep.` : t`Here you will see where targets gather, how far apart they are and what changes.`}</p>
            <p className="soft">{t`Search some images of the same place for targets first, and review the targets.`}</p>
            <button className="main" onClick={() => app.review('map')}>{t`Go to the map`}</button>
          </div>
        ) : choosing && group ? (
          <Choose group={group} off={view.off} change={(off) => change({ off })} />
        ) : waiting.length > 0 && !ready ? (
          <div className="begin">
            <h3>{t`Review first`}</h3>
            <p>{waitingFor(many(targetsIn(waiting), 'target'), waiting.length)}</p>
            <p className="soft">{t`Insights count only targets that you kept, so that no false find becomes a pattern.`}</p>
            <button className="main" onClick={toReview}>{t`Review the targets`}</button>
          </div>
        ) : found ? (
          <Told found={found} topic={view.topic} choose={(topic) => change({ topic })} />
        ) : (
          <div className="begin">
            {busy && <><h3>{t`Looking at ${many(ready, 'image')}…`}</h3><p className="soft">{t`The first time, each radar image is compared with the optical images. That can take a few minutes.`}</p></>}
            {problem && <p>{problem}</p>}
            {areas && !chosen.length && <p>{t`Choose at least one image.`}</p>}
          </div>
        )}
        </section>
        {app.status && app.status.chat !== 'none' && <Chat talking={talking} card={app.status.chat !== 'no_card'} show={setTarget} />}
      </div>
      <Stage dark={dark} found={found} topic={view.topic} target={target} leave={() => setTarget(null)} talking={talking} />
    </div>
  );
}

/** An image can be in the area of its job and in that of all images. */
const keyOf = (area: AreaImages) => `${area.group_id ?? area.within} ${area.image_ids[0]}`;

function nameOf(area: AreaImages, areas: AreaImages[], groups: Group[]): string {
  const count = many(area.image_ids.length, 'image');
  const same = areas.filter((a) => a.within === area.within && a.group_id === area.group_id);
  const place = same.indexOf(area) + 1;
  if (same.length === areas.length && area.within !== 'group') return t`Area ${place}, ${count}`; // there are no jobs
  const job = area.within === 'all' ? t`All jobs` : area.within === 'none' ? t`Not in a job` : groups.find((g) => g.id === area.group_id)?.name ?? '';
  return same.length > 1 ? t`${job}, area ${place}, ${count}` : t`${job}, ${count}`;
}

const waitingFor = (targets: string, images: number) => t`${targets} in ${many(images, 'image')} to review first.`;

/** Which images count. */
function Choose({ group, off, change }: { group: AreaImages; off: Set<string>; change: (off: Set<string>) => void }) {
  const app = useApp();
  const images = group.image_ids.map((id) => app.images.find((i) => i.id === id)).filter((i) => !!i);
  return (
    <div className="told">
      <Pages items={images} height={2.9} empty={t`No images.`}>
        {(image) => (
          <label className="item" key={image.id}>
            <input type="checkbox" checked={!off.has(image.id)} onChange={() => { const now = new Set(off); if (!now.delete(image.id)) now.add(image.id); change(now); }} />
            <span className="cut">{imageName(image)}</span>
            <span className="state">{group.to_review[image.id] ? t`${group.to_review[image.id]!} to review` : many(image.targets, 'target')}</span>
          </label>
        )}
      </Pages>
    </div>
  );
}

function Told({ found, topic, choose }: { found: Insights; topic: Topic; choose: (topic: Topic) => void }) {
  const app = useApp();
  const short = useMemo(() => {
    const clear = found.findings.filter((f) => f.strength === 'clear');
    const topics = [...new Set(clear.map((f) => f.topic))];
    return topics.length ? topics.map((t) => clear.find((f) => f.topic === t)!) : found.findings.slice(0, 3);
  }, [found]);
  const shown = topic === 'short' ? short : found.findings.filter((f) => f.topic === topic);
  const failed = found.checks.filter((c) => !c.passed).length;
  const names = new Map(app.images.map((i) => [i.id, imageName(i)]));
  return (
    <div className="told">
      <div className="topics" role="group" aria-label={t`Topic`}>
        {(Object.keys(TOPIC) as Topic[]).filter((t) => found.motion || (t !== 'traffic' && t !== 'standing')).map((t) => <button key={t} aria-pressed={t === topic} onClick={() => choose(t)}>{TOPIC[t]}{t === 'checks' && failed ? ' !' : ''}</button>)}
      </div>
      {topic === 'odd' ? (
        <Pages key={topic} items={found.odd} height={5} empty={t`Every target fits the pattern.`}>
          {(o) => (
            <div className="item odd" key={o.why + o.target_id}>
              <div><b>{ODD[o.why]}</b><span className="soft two-lines" title={o.about}>{o.about}</span></div>
              <button title={t`Open ${names.get(o.image_id) ?? t`its image`} on the map`} onClick={() => app.show(o.image_id, o.target_id, app.jobId === null)}>{t`Show`}</button>
            </div>
          )}
        </Pages>
      ) : topic === 'accuracy' ? (
        <Pages key={topic} items={[null, ...found.accuracy.pairs]} height={5.4} empty="">
          {(p) => p ? (
            <div className="item one" key={p.first + p.second}>
              <b>{PAIR[p.kind]}: {p.good ? t`${Math.round(Math.hypot(p.east_m!, p.north_m!))} m apart, within ${Math.round(p.doubt_m!)} m` : t`could not be measured`}</b>
              <span className="soft cut">{names.get(p.first)}</span><span className="soft cut">{names.get(p.second)}</span>
            </div>
          ) : <Summary key="summary" found={found} />}
        </Pages>
      ) : topic === 'checks' ? (
        <Pages key={topic} items={found.checks} height={5.4} empty={t`Too few targets to check anything.`}>
          {(c) => <div className="item one" key={c.what}><b>{c.passed ? t`✓ Agrees` : t`! Differs, so it is left out`}</b><span className="soft two-lines" title={c.what}>{c.what}</span><span className="soft cut">{t`${c.first} and ${c.second}`}</span></div>}
        </Pages>
      ) : (
        <Pages key={topic} items={shown} height={10.4} empty={found.withheld.includes(topic as Finding['topic']) ? t`Left out, because a check failed. See Checks.` : t`The images do not show enough to say anything here.`}>
          {(f, i) => <div className="finding" key={i}><p title={f.text}>{f.strength === 'possible' && <b className="maybe">{t`Possible:`} </b>}{f.text}</p><small title={f.based_on}>{f.based_on}</small></div>}
        </Pages>
      )}
    </div>
  );
}

function Summary({ found }: { found: Insights }) {
  const a = found.accuracy;
  const between = a.typical_m['optical-radar'];
  return (
    <div className="item one">
      <b>{between !== undefined ? t`Radar and optical images lie ${Math.round(between)} m apart` : found.basis === 'both' ? t`Radar to optical could not be measured` : t`Only one kind of image, nothing to compare`}</b>
      <span className="soft two-lines">{Object.keys(a.corrected).length ? t`The radar targets were moved by what was measured, so that they fit.` : t`The targets stay where the images show them.`}</span>
    </div>
  );
}

function Stage({ dark, found, topic, target, leave, talking }: { talking: Talking; dark: boolean; found: Insights | null; topic: Topic; target: ShownTarget | null; leave: () => void }) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<InsightMap | null>(null);
  useKeys({ BracketLeft: () => chart?.zoom(-1), BracketRight: () => chart?.zoom(1) });
  const [at, setAt] = useState<{ lng: number; lat: number } | null>(null);
  const [surface, setSurface] = useState<Surface>('all');
  const [targets, setTargets] = useState(true);
  useEffect(() => {
    const made = new InsightMap(host.current!, dark ? 'dark' : 'light', ({ lng, lat }) => setAt({ lng, lat }));
    setChart(made);
    return () => made.close();
  }, [dark]);
  // Newer numbers of the same place leave the choice alone.
  const motion = found?.motion;
  const first = (motion !== false && SURFACE[topic]) || 'all';
  useEffect(() => setSurface(first), [topic, first]); // not when the numbers arrive: a choice made then stays
  const most = useMemo(() => {
    if (!found || surface === 'occupied') return 1;
    const known = found.grid[surface].filter((v) => v !== null).sort((a, b) => a - b);
    return known[Math.floor(known.length * 0.995)] || known.at(-1) || 1;
  }, [found, surface]);
  const went = useRef<{ chart: InsightMap; west: number; north: number } | null>(null);
  useEffect(() => {
    if (!found || !chart) return;
    // An image more changes the numbers, and seldom the area.
    const { west, north } = found.grid;
    const before = went.current;
    chart.setInsights(found, before?.chart !== chart || before.west !== west || before.north !== north);
    went.current = { chart, west, north };
  }, [chart, found]);
  useEffect(() => { if (found) chart?.setSurface(found, surface, most); }, [chart, found, surface, most]);
  useEffect(() => chart?.show({ lanes: ['short', 'crowding', 'traffic', 'odd'].includes(topic), places: ['short', 'crowding', 'standing', 'odd'].includes(topic), targets, gaps: topic === 'spacing' }), [chart, topic, targets]);

  // The target that an answer named, with a frame around it.
  const named = target ? app.targets.features.find((f) => f.properties!.id === target.id) : undefined;
  const image = target ? app.images.find((i) => i.id === target.image_id) : undefined;
  useEffect(() => chart?.point(named as GeoJSON.Feature<GeoJSON.Point> | undefined), [chart, named]);

  const under = found && at ? valueAt(found.grid, surface, at) : null;
  const say = (v: number) => (surface === 'occupied' ? percent(v) : surface === 'seen' ? String(v) : v.toFixed(most < 1 ? 2 : 1));
  const unit = found ? SURFACES[surface].unit.replace('AREA', ground(found)).replace('NEAR', near(found.near_m)) : '';
  return (
    <section className="stage">
      <div className="chart" ref={host} role="application" aria-label={t`Map of the insights. The mouse wheel zooms, dragging moves.`} />
      <div className="tools">
        <select aria-label={t`Colours show`} value={surface} disabled={!found} onChange={(e) => setSurface(e.target.value as Surface)}>
          {Object.entries(SURFACES).filter(([id]) => found?.motion !== false || (id !== 'moving' && id !== 'standing')).map(([id, { name }]) => <option key={id} value={id}>{name}</option>)}
        </select>
        <button aria-pressed={targets} onClick={() => setTargets(!targets)}>{t`Targets`}</button>
        <button aria-label={t`Zoom in`} title={t`Zoom in, with ]`} onClick={() => chart?.zoom(1)}>+</button>
        <button aria-label={t`Zoom out`} title={t`Zoom out, with [`} onClick={() => chart?.zoom(-1)}>−</button>
      </div>
      {found && (
        <div className="foot key">
          <span>0</span>
          <span className="ramp" style={{ background: `linear-gradient(90deg, ${RAMP[dark ? 'dark' : 'light'].map((c) => `rgb(${c.join()})`).join()})` }} />
          <span>{leftToRight(`${say(most)}${surface === 'occupied' || surface === 'seen' ? '' : '+'}`)}</span>
          <span className="soft cut">{under === null ? unit : t`here ${say(under)} ${unit}`}</span>
        </div>
      )}
      {target && image ? (
        <div className="card" aria-label={t`Target from an answer`}>
          <h3>{imageName(image)}</h3>
          <dl><dt>{t`Size`}</dt><dd>{(named && sizeOf(named.properties!)) || t`not known`}</dd>{app.moves && <><dt>{t`Motion`}</dt><dd>{named ? word(named.properties!.motion) : t`not known`}</dd></>}</dl>
          <div className="row wrap"><button className="main" onClick={() => app.show(target.image_id, target.id, app.jobId === null)}>{t`See it in the image`}</button><button onClick={() => { if (found) chart?.setInsights(found); leave(); }}>{t`Back to the area`}</button></div>
        </div>
      ) : found && <Graphs found={found} topic={topic} />}
      {talking.tables && <Board tables={talking.tables} close={() => talking.lay(null)} />}
    </section>
  );
}

function valueAt(grid: Insights['grid'], surface: Surface, { lng, lat }: { lng: number; lat: number }): number | null {
  const high = (v: number) => Math.log(Math.tan(Math.PI / 4 + (v * Math.PI) / 360));
  const column = Math.floor(((lng - grid.west) / (grid.east - grid.west)) * grid.columns);
  const row = Math.floor(((high(grid.north) - high(lat)) / (high(grid.north) - high(grid.south))) * grid.rows);
  return column < 0 || row < 0 || column >= grid.columns || row >= grid.rows ? null : grid[surface][row * grid.columns + column] ?? null;
}

/** The chart that belongs to a topic, over a corner of the map. */
function Graphs({ found, topic }: { found: Insights; topic: Topic }) {
  const app = useApp();
  const [second, setSecond] = useState(false);
  useEffect(() => setSecond(false), [topic]);
  const some = (bars: Bars) => bars.some((b) => b.value > 0);
  const charts: { name: string; about: React.ReactNode; says?: string }[] = [];
  const bars = (name: string, values: Bars, says?: string) => { if (some(values)) charts.push({ name, says, about: <Chart name={name} bars={values} /> }); };
  if (topic === 'traffic') {
    if (some(found.courses)) charts.push({ name: t`Directions`, says: t`Where moving targets head. A larger wedge means more targets.`, about: <Rose bars={found.courses} /> });
    bars(t`Speed`, found.speeds, t`How many moving targets go at each speed.`);
  }
  if (topic === 'spacing') { // to the nearest other target
    if (found.motion) bars(t`Moving targets`, found.moving_gaps?.bars ?? []);
    bars(found.motion ? t`Standing targets` : t`All targets`, found.standing_gaps?.bars ?? []);
  }
  if (topic === 'time') charts.push({ name: t`Targets on ${ground(found)}`, about: <Days images={found.images} on={ground(found)} /> });
  if (topic === 'targets') {
    bars(t`Length`, found.lengths);
    bars(found.ais.length ? 'AIS' : t`Type, a guess`, found.ais.length ? found.ais.map((b) => ({ ...b, name: AIS[b.name as keyof typeof AIS] ?? b.name })) : found.types.slice(0, 7).map((b) => ({ ...b, name: kindOf(app.algorithm, b.name) })));
  }
  if (!charts.length) return null;
  const now = charts[second && charts.length > 1 ? 1 : 0]!;
  return (
    <div className="card graphs">
      {charts.length > 1 ? <div className="row">{charts.map((c, i) => <button key={c.name} aria-pressed={c === now} onClick={() => setSecond(i === 1)}>{c.name}</button>)}</div> : <h3>{now.name}</h3>}
      {now.says && <p className="soft">{now.says}</p>}
      {now.about}
    </div>
  );
}

function Chart({ name, bars }: { name: string; bars: Bars }) {
  const most = Math.max(...bars.map((b) => b.value));
  return <div className="bars" role="img" aria-label={`${name}: ${bars.map((b) => `${b.name} ${b.value}`).join(', ')}`}>{bars.map((b) => <div key={b.name}><span className="cut">{b.name}</span><i style={{ width: `${(b.value / most) * 100}%` }} /><b>{b.value}</b></div>)}</div>;
}

/** One column for each image, in the order of time. A hollow column stands for too little ground seen. */
function Days({ images, on }: { on: string; images: Insights['images'] }) {
  const most = Math.max(...images.map((i) => i.density ?? 0)) || 1;
  return (
    <>
      <div className="days">
        {images.map((i) => (
          <i key={i.id} className={i.satellite === 'S1' ? 'radar' : undefined} style={{ height: `${Math.max(2, ((i.density ?? 0) / most) * 100)}%` }}
            title={t`${SATELLITE[i.satellite]}, ${i.time_utc.slice(0, 10)}, ${i.clock} by the sun: ${i.targets} targets, ${i.density === null ? t`too little of the area seen` : t`${i.density} on ${on}`}, ${percent(i.seen_share)} of the area seen`} />
        ))}
      </div>
      <div className="row soft"><span>{images[0]!.time_utc.slice(0, 10)}</span><span className="push">{images.at(-1)!.time_utc.slice(0, 10)}</span></div>
      <div className="row soft"><i className="dot" />{t`optical`} <i className="dot radar" />{t`radar`} <span className="push">{t`highest ${most}`}</span></div>
    </>
  );
}

/** Where moving targets head. The surface of each part shows the number. */
function Rose({ bars }: { bars: Bars }) {
  const most = Math.max(...bars.map((b) => b.value));
  const at = (far: number, degrees: number) => `${(far * Math.sin((degrees * Math.PI) / 180)).toFixed(1)},${(-far * Math.cos((degrees * Math.PI) / 180)).toFixed(1)}`;
  return (
    <svg className="rose" viewBox="-115 -112 230 224" role="img" aria-label={t`Directions: ${bars.filter((b) => b.value).map((b) => `${b.name} ${b.value}`).join(', ')}`}>
      <circle r="45" /><circle r="90" />
      {bars.map((b, i) => { const far = 90 * Math.sqrt(b.value / most); return b.value > 0 && <path key={b.name} d={`M0,0L${at(far, i * 22.5 - 10)}A${far},${far} 0 0 1 ${at(far, i * 22.5 + 10)}Z`}><title>{`${b.name}: ${b.value}`}</title></path>; })}
      {['N', 'E', 'S', 'W'].map((w, i) => <text key={w} x={102 * Math.sin((i * Math.PI) / 2)} y={5 - 100 * Math.cos((i * Math.PI) / 2)}>{w}</text>)}
    </svg>
  );
}
