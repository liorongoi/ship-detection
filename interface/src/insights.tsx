// What the reviewed ships of many images tell about an area.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type AreaImages, type Insights } from './api';
import { InsightMap, RAMP, type Surface } from './insightmap';
import { imageName } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { AIS, many, percent, SATELLITE, TYPE } from './text';

type Topic = 'short' | 'crowding' | 'traffic' | 'standing' | 'spacing' | 'time' | 'ships' | 'odd' | 'accuracy' | 'checks';
type Finding = Insights['findings'][number];
type Bars = { name: string; value: number }[];

const TOPIC: Record<Topic, string> = {
  short: 'In short', crowding: 'Crowding', traffic: 'Lanes', standing: 'Standing', spacing: 'Distances', time: 'Days', ships: 'Ships', odd: 'Unusual', accuracy: 'Accuracy', checks: 'Checks',
};
/** What the map shows first for each topic. */
const SURFACE: Partial<Record<Topic, Surface>> = { traffic: 'moving', standing: 'standing', spacing: 'moving', time: 'seen' };
const SURFACES: Record<Surface, { name: string; unit: string }> = {
  all: { name: 'All ships', unit: 'ships in 100 km²' },
  moving: { name: 'Moving ships', unit: 'moving ships in 100 km²' },
  standing: { name: 'Standing ships', unit: 'standing ships in 100 km²' },
  occupied: { name: 'How often a ship is near', unit: 'of images with a ship within 1.5 km' },
  seen: { name: 'How often it was seen', unit: 'images show this place' },
};
const ODD: Record<Insights['odd'][number]['why'], string> = {
  against_lane: 'Against a lane', same_spot: 'Always at one spot', side_by_side: 'Side by side', alone: 'Standing alone',
};
const PAIR: Record<Insights['accuracy']['pairs'][number]['kind'], string> = {
  'optical-optical': 'Optical to optical', 'radar-radar': 'Radar to radar', 'optical-radar': 'Optical to radar',
};

// Kept while other screens are open.
let last = { topic: 'short' as Topic, first: '', skip: false, off: new Set<string>() };

export function InsightsScreen({ dark }: { dark: boolean }) {
  const app = useApp();
  const [areas, setAreas] = useState<AreaImages[] | null>(null);
  const [view, setView] = useState(last);
  const change = (part: Partial<typeof last>) => { last = { ...last, ...part }; setView(last); };
  const [found, setFound] = useState<Insights | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [report, setReport] = useState<{ folder: string; busy: boolean } | null>(null);

  useEffect(() => {
    let here = true;
    api.insightAreas().then((a) => here && setAreas(a), (e: Error) => here && setProblem(e.message));
    return () => { here = false; };
  }, [app.images, app.ships]);

  const group = areas?.find((a) => a.image_ids[0] === view.first) ?? areas?.[0];
  const chosen = useMemo(() => group?.image_ids.filter((id) => !view.off.has(id)) ?? [], [group, view.off]);
  const waiting = chosen.filter((id) => group!.to_review[id]);
  const ready = chosen.length - waiting.length;
  const ask = !waiting.length || view.skip ? chosen.join() : '';

  useEffect(() => {
    setFound(null);
    setProblem('');
    setReport(null);
    if (!ask || !ready) return;
    let here = true;
    setBusy(true);
    api.insights(ask.split(','), app.area)
      .then((f) => here && setFound(f), (e: Error) => here && setProblem(e.message))
      .finally(() => here && setBusy(false));
    return () => { here = false; setBusy(false); };
  }, [ask, ready, app.area, app.ships]);

  const write = async () => {
    setReport({ folder: '', busy: true });
    const done = await app.attempt(async () => setReport({ folder: (await api.writeReport(chosen, app.area)).folder, busy: false }));
    if (!done) setReport(null);
  };
  const open = () => app.attempt(() => api.openReport(report!.folder.split(/[\\/]/).pop()!));

  return (
    <div className="map insights">
      <div className="side">
        <div className="row">
          <h2>Insights</h2>
          {areas && areas.length > 1 && (
            <select aria-label="Area" value={group?.image_ids[0]} onChange={(e) => change({ first: e.target.value, skip: false, off: new Set() })}>
              {areas.map((a, i) => <option key={a.image_ids[0]} value={a.image_ids[0]}>Area {i + 1}, {many(a.image_ids.length, 'image')}</option>)}
            </select>
          )}
          {group && <button className="push" aria-pressed={choosing} onClick={() => setChoosing(!choosing)}>{choosing ? 'Done' : `Images: ${chosen.length}`}</button>}
        </div>
        {areas && !group ? (
          <div className="begin">
            <p>Here you will see where ships gather, the lanes they follow and how far apart they keep.</p>
            <p className="soft">Search some images of the same water for ships first, and review the ships.</p>
            <button className="main" onClick={() => app.go('map')}>Go to the map</button>
          </div>
        ) : choosing && group ? (
          <Choose group={group} off={view.off} change={(off) => change({ off })} />
        ) : waiting.length > 0 && !view.skip ? (
          <div className="begin">
            <h3>Review first</h3>
            <p>{many(waiting.reduce((sum, id) => sum + group!.to_review[id]!, 0), 'ship')} in {many(waiting.length, 'image')} still {waiting.length === 1 ? 'waits' : 'wait'} for your decision.</p>
            <p className="soft">Insights count only ships that you kept, so that a wave or a platform does not become traffic.</p>
            <div className="row wrap">
              <button className="main" onClick={() => app.go('gallery')}>Review the ships</button>
              {ready > 0 && <button onClick={() => change({ skip: true })}>Go on without {waiting.length === 1 ? 'this image' : 'these images'}</button>}
            </div>
          </div>
        ) : found ? (
          <Told found={found} topic={view.topic} choose={(topic) => change({ topic })} />
        ) : (
          <div className="begin">
            {busy && <><h3>Looking at {many(ready, 'image')}…</h3><p className="soft">The first time, each radar image is compared with the optical images. That can take a few minutes.</p></>}
            {problem && <p>{problem}</p>}
            {areas && !chosen.length && <p>Choose at least one image.</p>}
          </div>
        )}
        {found && !choosing && (
          <div className="row wrap">
            {report?.folder ? <><button className="main" onClick={open}>Open the report</button><span className="soft cut" title={report.folder}>{report.folder}</span></>
              : <button className="main" disabled={report?.busy} onClick={write}>{report?.busy ? 'Writing…' : 'Write the report'}</button>}
          </div>
        )}
      </div>
      <Stage dark={dark} found={found} topic={view.topic} />
    </div>
  );
}

/** Which images count. */
function Choose({ group, off, change }: { group: AreaImages; off: Set<string>; change: (off: Set<string>) => void }) {
  const app = useApp();
  const images = group.image_ids.map((id) => app.images.find((i) => i.id === id)).filter((i) => !!i);
  return (
    <div className="told">
      <Pages items={images} height={2.9} empty="No images.">
        {(image) => (
          <label className="item" key={image.id}>
            <input type="checkbox" checked={!off.has(image.id)} onChange={() => { const now = new Set(off); if (!now.delete(image.id)) now.add(image.id); change(now); }} />
            <span className="cut">{imageName(image)}</span>
            <span className="state">{group.to_review[image.id] ? `${group.to_review[image.id]} to review` : many(image.ships, 'ship')}</span>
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
      <div className="topics" role="group" aria-label="Topic">
        {(Object.keys(TOPIC) as Topic[]).map((t) => <button key={t} aria-pressed={t === topic} onClick={() => choose(t)}>{TOPIC[t]}{t === 'checks' && failed ? ' !' : ''}</button>)}
      </div>
      {topic === 'odd' ? (
        <Pages key={topic} items={found.odd} height={5} empty="Every ship fits the pattern.">
          {(o) => (
            <div className="item odd" key={o.why + o.ship_id}>
              <div><b>{ODD[o.why]}</b><span className="soft two-lines" title={o.about}>{o.about}</span></div>
              <button title={`Open ${names.get(o.image_id) ?? 'its image'} on the map`} onClick={() => app.show(o.image_id, o.ship_id)}>Show</button>
            </div>
          )}
        </Pages>
      ) : topic === 'accuracy' ? (
        <Pages key={topic} items={[null, ...found.accuracy.pairs]} height={5.4} empty="">
          {(p) => p ? (
            <div className="item one" key={p.first + p.second}>
              <b>{PAIR[p.kind]}: {p.good ? `${Math.round(Math.hypot(p.east_m!, p.north_m!))} m apart, within ${Math.round(p.doubt_m!)} m` : 'could not be measured'}</b>
              <span className="soft cut">{names.get(p.first)}</span><span className="soft cut">{names.get(p.second)}</span>
            </div>
          ) : <Summary key="summary" found={found} />}
        </Pages>
      ) : topic === 'checks' ? (
        <Pages key={topic} items={found.checks} height={5.4} empty="Too few ships to check anything.">
          {(c) => <div className="item one" key={c.what}><b>{c.passed ? '✓ Agrees' : '! Differs, so it is left out'}</b><span className="soft two-lines" title={c.what}>{c.what}</span><span className="soft cut">{c.first} and {c.second}</span></div>}
        </Pages>
      ) : (
        <Pages key={topic} items={shown} height={12.2} empty={found.withheld.includes(topic as Finding['topic']) ? 'Left out, because a check failed. See Checks.' : 'The images do not show enough to say anything here.'}>
          {(f, i) => <div className="finding" key={i}><p title={f.text}>{f.strength === 'possible' && <b className="maybe">Possible: </b>}{f.text}</p><small title={f.based_on}>{f.based_on}</small></div>}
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
      <b>{between !== undefined ? `Radar and optical images lie ${Math.round(between)} m apart` : found.basis === 'both' ? 'Radar to optical could not be measured' : 'Only one kind of image, nothing to compare'}</b>
      <span className="soft two-lines">{Object.keys(a.corrected).length ? 'The radar ships were moved by what was measured, so that they fit.' : 'The ships stay where the images show them.'}</span>
    </div>
  );
}

function Stage({ dark, found, topic }: { dark: boolean; found: Insights | null; topic: Topic }) {
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<InsightMap | null>(null);
  const [at, setAt] = useState<{ lng: number; lat: number } | null>(null);
  const [surface, setSurface] = useState<Surface>('all');
  const [ships, setShips] = useState(true);
  useEffect(() => {
    const made = new InsightMap(host.current!, dark ? 'dark' : 'light', ({ lng, lat }) => setAt({ lng, lat }));
    setChart(made);
    return () => made.close();
  }, [dark]);
  useEffect(() => setSurface(SURFACE[topic] ?? 'all'), [topic]);
  const most = useMemo(() => {
    if (!found || surface === 'occupied') return 1;
    const known = found.grid[surface].filter((v) => v !== null).sort((a, b) => a - b);
    return known[Math.floor(known.length * 0.995)] || known.at(-1) || 1;
  }, [found, surface]);
  useEffect(() => { if (found) chart?.setInsights(found); }, [chart, found]);
  useEffect(() => { if (found) chart?.setSurface(found, surface, most); }, [chart, found, surface, most]);
  useEffect(() => chart?.show({ lanes: ['short', 'crowding', 'traffic', 'odd'].includes(topic), places: ['short', 'crowding', 'standing', 'odd'].includes(topic), ships, gaps: topic === 'spacing' }), [chart, topic, ships]);

  const under = found && at ? valueAt(found.grid, surface, at) : null;
  const say = (v: number) => (surface === 'occupied' ? percent(v) : surface === 'seen' ? String(v) : v.toFixed(1));
  return (
    <section className="stage">
      <div className="chart" ref={host} role="application" aria-label="Map of the insights. The mouse wheel zooms, dragging moves." />
      <div className="tools">
        <select aria-label="Colours show" value={surface} disabled={!found} onChange={(e) => setSurface(e.target.value as Surface)}>
          {Object.entries(SURFACES).map(([id, { name }]) => <option key={id} value={id}>{name}</option>)}
        </select>
        <button aria-pressed={ships} onClick={() => setShips(!ships)}>Ships</button>
        <button aria-label="Zoom in" title="Zoom in" onClick={() => chart?.zoom(1)}>+</button>
        <button aria-label="Zoom out" title="Zoom out" onClick={() => chart?.zoom(-1)}>−</button>
      </div>
      {found && (
        <div className="foot key">
          <span>0</span>
          <span className="ramp" style={{ background: `linear-gradient(90deg, ${RAMP.map((c) => `rgb(${c.join()})`).join()})` }} />
          <span>{say(most)}{surface === 'occupied' || surface === 'seen' ? '' : '+'}</span>
          <span className="soft cut">{under === null ? SURFACES[surface].unit : `here ${say(under)} ${SURFACES[surface].unit}`}</span>
        </div>
      )}
      {found && <Graphs found={found} topic={topic} />}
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
  const [second, setSecond] = useState(false);
  useEffect(() => setSecond(false), [topic]);
  const some = (bars: Bars) => bars.some((b) => b.value > 0);
  const charts: { name: string; about: React.ReactNode }[] = [];
  const bars = (name: string, values: Bars) => { if (some(values)) charts.push({ name, about: <Chart name={name} bars={values} /> }); };
  if (topic === 'traffic') {
    if (some(found.courses)) charts.push({ name: 'Directions', about: <Rose bars={found.courses} /> });
    bars('Speed', found.speeds);
  }
  if (topic === 'spacing') {
    bars('Between moving ships', found.moving_gaps?.bars ?? []);
    bars('Between standing ships', found.standing_gaps?.bars ?? []);
  }
  if (topic === 'time') charts.push({ name: 'Ships on 1,000 km²', about: <Days images={found.images} /> });
  if (topic === 'ships') {
    bars('Length', found.lengths);
    bars(found.ais.length ? 'AIS' : 'Type, a guess', found.ais.length ? found.ais.map((b) => ({ ...b, name: AIS[b.name as keyof typeof AIS] ?? b.name })) : found.types.slice(0, 7).map((b) => ({ ...b, name: TYPE[b.name] ?? b.name })));
  }
  if (!charts.length) return null;
  const now = charts[second && charts.length > 1 ? 1 : 0]!;
  return (
    <div className="card graphs">
      {charts.length > 1 ? <div className="row">{charts.map((c, i) => <button key={c.name} aria-pressed={c === now} onClick={() => setSecond(i === 1)}>{c.name}</button>)}</div> : <h3>{now.name}</h3>}
      {now.about}
    </div>
  );
}

function Chart({ name, bars }: { name: string; bars: Bars }) {
  const most = Math.max(...bars.map((b) => b.value));
  return <div className="bars" role="img" aria-label={`${name}: ${bars.map((b) => `${b.name} ${b.value}`).join(', ')}`}>{bars.map((b) => <div key={b.name}><span className="cut">{b.name}</span><i style={{ width: `${(b.value / most) * 100}%` }} /><b>{b.value}</b></div>)}</div>;
}

/** One column for each image, in the order of time. A hollow column stands for too little water seen. */
function Days({ images }: { images: Insights['images'] }) {
  const most = Math.max(1, ...images.map((i) => i.per_1000_km2 ?? 0));
  return (
    <>
      <div className="days">
        {images.map((i) => (
          <i key={i.id} className={i.satellite === 'S1' ? 'radar' : undefined} style={{ height: `${Math.max(2, ((i.per_1000_km2 ?? 0) / most) * 100)}%` }}
            title={`${SATELLITE[i.satellite]}, ${i.time_utc.slice(0, 10)}, ${i.clock} by the sun: ${i.ships} ships, ${i.per_1000_km2 === null ? 'too little water seen' : `${Math.round(i.per_1000_km2)} on 1,000 km²`}, ${percent(i.seen_share)} of the water seen`} />
        ))}
      </div>
      <div className="row soft"><span>{images[0]!.time_utc.slice(0, 10)}</span><span className="push">{images.at(-1)!.time_utc.slice(0, 10)}</span></div>
      <div className="row soft"><i className="dot" />optical <i className="dot radar" />radar <span className="push">highest {Math.round(most)}</span></div>
    </>
  );
}

/** Where moving ships head. The surface of each part shows the number. */
function Rose({ bars }: { bars: Bars }) {
  const most = Math.max(...bars.map((b) => b.value));
  const at = (far: number, degrees: number) => `${(far * Math.sin((degrees * Math.PI) / 180)).toFixed(1)},${(-far * Math.cos((degrees * Math.PI) / 180)).toFixed(1)}`;
  return (
    <svg className="rose" viewBox="-115 -112 230 224" role="img" aria-label={`Directions: ${bars.filter((b) => b.value).map((b) => `${b.name} ${b.value}`).join(', ')}`}>
      <circle r="45" /><circle r="90" />
      {bars.map((b, i) => { const far = 90 * Math.sqrt(b.value / most); return b.value > 0 && <path key={b.name} d={`M0,0L${at(far, i * 22.5 - 10)}A${far},${far} 0 0 1 ${at(far, i * 22.5 + 10)}Z`}><title>{`${b.name}: ${b.value}`}</title></path>; })}
      {['N', 'E', 'S', 'W'].map((w, i) => <text key={w} x={102 * Math.sin((i * Math.PI) / 2)} y={5 - 100 * Math.cos((i * Math.PI) / 2)}>{w}</text>)}
    </svg>
  );
}
