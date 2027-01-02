// Every target as a small picture, to accept or decline with the keyboard (REV-2 to REV-6, UI-8).
import { useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type Ref } from 'react';
import { cropAddress, type Target } from './api';
import { boxAround } from './boxes';
import { Closer } from './closer';
import { imageName } from './jobs';
import { useApp, useKept, type Targets } from './state';
import { AIS, FLAG, kindOf, percent, REVIEW, SATELLITE, sizeOf } from './text';
import { many, rtl, t, word } from './language';

type Feature = Targets['features'][number];
type Show = 'waiting' | 'kept' | 'declined' | 'removed' | 'all';
type Sort = 'doubtful' | 'sure' | 'long' | 'short' | 'image';

const SHOW: Record<Show, string> = { waiting: t`To review`, kept: t`Accepted`, declined: t`Declined`, removed: t`Removed by a filter`, all: t`All` };
const SORT: Record<Sort, string> = { doubtful: t`Doubtful first`, sure: t`Certain first`, long: t`Longest first`, short: t`Shortest first`, image: t`By image` };
const KEYS: [string, string][] = [['← → ↑ ↓', t`move`], ['PgUp PgDn', t`page`], ['A', t`accept`], ['D', t`decline`], ['U', t`undo`], ['S', t`moving or standing`], ['Space', t`tick`], ['Ctrl+A', t`tick all`], ['Enter', t`look closer`], ['M', t`map and back`], ['Ctrl', t`boxes`]];

const state = ({ properties: p }: Feature): Show =>
  p!.review === 'declined' ? 'declined' : p!.review !== 'unreviewed' ? 'kept' : p!.removed ? 'removed' : 'waiting';
const by = (key: string, empty: number) => (f: Feature) => (f.properties![key] as number | null) ?? empty;
const ORDER: Record<Sort, (a: Feature, b: Feature) => number> = {
  doubtful: (a, b) => by('confidence', 2)(a) - by('confidence', 2)(b),
  sure: (a, b) => by('confidence', 2)(b) - by('confidence', 2)(a),
  long: (a, b) => by('length', -1)(b) - by('length', -1)(a),
  short: (a, b) => by('length', 1e9)(a) - by('length', 1e9)(b),
  image: () => 0,
};

// Kept when the operator goes to the map and comes back.
let last = { show: 'waiting' as Show, where: '', flag: '', sort: 'doubtful' as Sort };
/** What else the operator left to look at the map. `order` has all targets of the list, from the one that was chosen on. */
let left: { scope: string; ticked: Set<string>; looking: boolean; order: string[] } | null = null;

/** How wide a picture is at least, in rem. */
const PICTURES = { small: 7.2, medium: 9.2, large: 11 };
type Pictures = keyof typeof PICTURES;
const GAP = 0.6;
const LINE = 1.26; // of the words under a picture

/** How many pictures fit. They may be a little smaller than asked for, if that makes room for one more row. */
function fitting(width: number, height: number, least: number, words: number): { columns: number; rows: number } {
  const across = (side: number) => Math.max(1, Math.floor((width + GAP) / (side + GAP)));
  const down = (columns: number) => Math.max(1, Math.floor((height + GAP) / ((width + GAP) / columns + words)));
  const columns = across(least);
  const rows = down(columns);
  for (let more = columns + 1; more <= across(least * 0.85); more++) if (down(more) > rows) return { columns: more, rows: down(more) };
  return { columns, rows };
}

const CROP_M = 800; // the service cuts out this much around a target

/** The targets of the chosen image, or of the whole job. `bar` comes before the choices above them, and `toMap` leaves for the map. */
export function Gallery({ dark, bar, toMap }: { dark: boolean; bar: ReactNode; toMap: Ref<() => void> }) {
  const app = useApp();
  const scope = `${app.jobId} ${app.single && app.imageId}`;
  if (left?.scope !== scope) left = null; // another image was chosen there
  const [looking, setLooking] = useState(left?.looking ?? false);
  const [view, setView] = useState(last);
  const [ticked, setTicked] = useState(left?.ticked ?? new Set<string>());
  const change = (part: Partial<typeof last>) => { last = { ...view, ...part }; setView(last); setTicked(new Set()); };
  const kinds = app.algorithm?.classes ?? [];
  const images = useMemo(() => new Map(app.images.map((i) => [i.id, i])), [app.images]);
  const satellites = [...new Set(app.jobImages.map((i) => i.satellite))];
  // Another job may have no images of the satellite that was asked for.
  const satellite = !app.single && satellites.some((s) => s === view.where) ? view.where : '';
  const within = useMemo(() => new Set(app.single && app.imageId ? [app.imageId] : app.jobImages.map((i) => i.id)), [app.single, app.imageId, app.jobImages]);
  const items = useMemo(() => app.targets.features
    .filter((f) => {
      const p = f.properties!;
      return within.has(p.image) && (view.show === 'all' || state(f) === view.show)
        && (!satellite || images.get(p.image)?.satellite === satellite)
        && (!view.flag || p.flags.split(';').includes(view.flag) || p.motion === view.flag || `ais ${p.ais}` === view.flag || `kind ${p.kind}` === view.flag);
    })
    .sort(ORDER[view.sort]), [app.targets, view, satellite, images, within]);
  const flags = useMemo(() => [...new Set(app.targets.features.flatMap((f) => (f.properties!.flags as string).split(';')))].filter(Boolean), [app.targets]);

  // Ticks are for what is in sight.
  const scoped = useRef(scope);
  useEffect(() => { if (scope !== scoped.current) { scoped.current = scope; setTicked(new Set()); setLooking(false); } }, [scope]);

  // Targets may have left the list on the map. Then the next one takes the place of the one that was chosen.
  useLayoutEffect(() => {
    if (!left) return;
    const { order } = left;
    left = null;
    const listed = new Set(items.map((f) => f.properties!.id as string));
    setTicked((old) => new Set([...old].filter((id) => listed.has(id))));
    if (!app.targetId || !listed.has(app.targetId)) app.setTarget(order.find((id) => listed.has(id)) ?? null);
    if (!listed.size) setLooking(false);
  }, []);

  const [pictures, setPictures] = useKept<Pictures>('pictures', 'small');
  const lines = pictures !== 'small' || view.show !== 'waiting' ? 2 : 1; // more pictures instead of the name of the image
  const host = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState({ columns: 1, rows: 1 });
  useLayoutEffect(() => {
    const measure = () => {
      const { clientWidth, clientHeight } = host.current!;
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      setFit(fitting(clientWidth / rem, clientHeight / rem, PICTURES[pictures], 0.5 + lines * LINE));
    };
    measure();
    const watcher = new ResizeObserver(measure);
    watcher.observe(host.current!);
    return () => watcher.disconnect();
  }, [pictures, lines]);

  const size = fit.columns * fit.rows;
  const at = Math.max(0, items.findIndex((f) => f.properties!.id === app.targetId));
  const page = Math.floor(at / size);
  const pages = Math.max(1, Math.ceil(items.length / size));
  const here = items[at];
  const choose = (index: number) => app.setTarget(items[Math.min(Math.max(index, 0), items.length - 1)]?.properties!.id ?? null);

  // In the closer look a decision is for the target that is seen there.
  const meant = () => (ticked.size && !looking ? [...ticked] : here ? [here.properties!.id as string] : []);
  const after = (ids: string[]) => {
    const taken = new Set(ids);
    const next = items.slice(at + 1).find((f) => !taken.has(f.properties!.id)) ?? items.slice(0, at).findLast((f) => !taken.has(f.properties!.id));
    app.setTarget(next?.properties!.id ?? null);
    if (!looking) setTicked(new Set());
    else if (!next) setLooking(false);
  };
  const decide = (review: Target['review']) => {
    const ids = meant();
    if (!ids.length) return;
    after(ids);
    app.decide(ids, review);
  };
  const other: Target['motion'] = here?.properties!.motion === 'moving' ? 'standing' : 'moving';
  const correct = async () => {
    const ids = meant();
    if (!ids.length || !(await app.correct(ids, other))) return;
    if (view.show === 'waiting') after(ids); // it has left this list
    else setTicked(new Set());
  };
  const tick = (id: string) => setTicked((old) => { const now = new Set(old); if (!now.delete(id)) now.add(id); return now; });
  const leave = () => {
    const ids = items.map((f) => f.properties!.id as string);
    left = { scope, ticked, looking, order: [...ids.slice(at), ...ids.slice(0, at).reverse()] };
  };
  const map = (id: string) => {
    leave();
    const target = items.find((f) => f.properties!.id === id)!;
    app.show(target.properties!.image, id, true);
  };
  // All of the image that is under review, and not only one target.
  useImperativeHandle(toMap, () => () => {
    leave();
    if (here) app.show(here.properties!.image, undefined, true);
    else app.review('map');
  });

  useKeys({
    [rtl ? 'ArrowLeft' : 'ArrowRight']: () => choose(at + 1), [rtl ? 'ArrowRight' : 'ArrowLeft']: () => choose(at - 1),
    ArrowDown: () => choose(at + fit.columns), ArrowUp: () => choose(at - fit.columns),
    PageDown: () => choose((page + 1) * size), PageUp: () => choose((page - 1) * size),
    a: () => decide('accepted'), d: () => decide('declined'), u: app.undo, ...(app.moves && { s: () => void correct() }),
    Enter: () => here && setLooking(true),
    ' ': () => here && !looking && tick(here.properties!.id), m: (event) => here && !event.repeat && map(here.properties!.id),
    // Every target in the list, on all its pages. The closer look is for one target, and Escape closes it.
    'ctrl+a': () => {
      if (looking) return;
      setTicked(new Set(items.map((f) => f.properties!.id)));
      (document.activeElement as HTMLElement | null)?.blur(); // or a list above would take the A that follows
    },
    ...(!looking && { Escape: () => setTicked(new Set()) }),
  });

  return (
    <div className="gallery">
      <div className="row wrap">
        {bar}
        <select aria-label={t`Show`} value={view.show} onChange={(e) => change({ show: e.target.value as Show })}>
          {Object.entries(SHOW).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
        {satellites.length > 1 && !app.single && (
          <select className="short" aria-label={t`Satellite`} value={satellite} onChange={(e) => change({ where: e.target.value })}>
            <option value="">{t`All satellites`}</option>
            {satellites.map((s) => <option key={s} value={s}>{t`Only ${SATELLITE[s]!}`}</option>)}
          </select>
        )}
        <select className="short" aria-label={t`Notes`} value={view.flag} onChange={(e) => change({ flag: e.target.value })}>
          <option value="">{t`Any note`}</option>
          {app.moves && <><option value="moving">{t`moving`}</option><option value="standing">{t`standing`}</option></>}
          {kinds.length > 1 && kinds.map((k) => <option key={k.name} value={`kind ${k.name}`}>{t`Type: ${k.title}`}</option>)}
          {flags.map((f) => <option key={f} value={f}>{FLAG[f] ?? f}</option>)}
          {app.aisLayers.length > 0 && Object.entries(AIS).map(([id, name]) => <option key={id} value={`ais ${id}`}>{t`AIS: ${name}`}</option>)}
        </select>
        <select aria-label={t`Order`} value={view.sort} onChange={(e) => change({ sort: e.target.value as Sort })}>
          {Object.entries(SORT).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
        <select aria-label={t`Size of the pictures`} value={pictures} onChange={(e) => setPictures(e.target.value as Pictures)}>
          <option value="small">{t`Small pictures`}</option><option value="medium">{t`Medium pictures`}</option><option value="large">{t`Large pictures`}</option>
        </select>
        <span className="soft">{many(items.length, 'target')}</span>
      </div>
      <div className="crops" ref={host} style={{ gridTemplateColumns: `repeat(${fit.columns}, minmax(0, 1fr))` }}>
        {!items.length && <p className="soft">{view.show === 'waiting' ? t`Nothing left to review.` : t`No targets match.`}</p>}
        {items.slice(page * size, (page + 1) * size).map((f) => {
          const p = f.properties!;
          const image = images.get(p.image);
          const now = p.removed && p.review === 'unreviewed' ? t`removed` : REVIEW[p.review as Target['review']];
          const name = image && imageName(image);
          return (
            <div className="crop" key={p.id} aria-selected={p.id === here?.properties!.id}>
              <button aria-label={t`Choose this target`} title={t`Look closer`} onClick={() => { app.setTarget(p.id); setLooking(true); }}>
                <Crop id={p.id} at={f.geometry.coordinates} />
                {app.moves && p.motion === 'moving' && <Goes heading={p.heading} />}
                {(app.boxes || (p.outline && app.marks)) && <Box target={f} />}
              </button>
              <input type="checkbox" aria-label={t`Tick this target`} checked={ticked.has(p.id)} onChange={() => tick(p.id)} />
              <div className="row" title={`${name ?? ''}, ${now}`}><b>{p.score === null ? t`drawn` : percent(p.confidence ?? p.score)}</b><span className="soft cut">{kinds.length > 1 && pictures !== 'small' ? `${kindOf(app.algorithm, p.kind)} ` : ''}{sizeOf(p)}</span>{pictures === 'large' && <span className="push cut">{now}</span>}</div>
              {lines > 1 && <span className="soft cut" title={image?.name}>{pictures === 'large' || view.show === 'waiting' ? name : now}</span>}
            </div>
          );
        })}
      </div>
      <div className="row wrap">
        <button className="main" disabled={!here} onClick={() => decide('accepted')}>{t`Accept`}{ticked.size ? ` ${ticked.size}` : ''}</button>
        <button disabled={!here} onClick={() => decide('declined')}>{t`Decline`}{ticked.size ? ` ${ticked.size}` : ''}</button>
        {app.moves && <button disabled={!here} title={t`Corrects the motion, and accepts the target`} onClick={() => void correct()}>{t`Mark as ${word(other)}`}{ticked.size ? ` (${ticked.size})` : ''}</button>}
        <button disabled={!app.canUndo} onClick={app.undo}>{t`Undo`}</button>
        <button disabled={!here} onClick={() => map(here!.properties!.id)}>{t`Show on the map`}</button>
        <span className="push" />
        {pages > 1 && <div className="pages">
          <button disabled={page === 0} onClick={() => choose((page - 1) * size)}>{t`‹ Back`}</button>
          <span>{t`Page ${page + 1} of ${pages}`}</span>
          <button disabled={page === pages - 1} onClick={() => choose((page + 1) * size)}>{t`Next ›`}</button>
        </div>}
        <span className="soft wide">{KEYS.filter(([key]) => key !== 'S' || app.moves).map(([key, name]) => <span key={key}><kbd>{key}</kbd> {name} </span>)}</span>
      </div>
      {looking && here && <Closer target={here} image={images.get(here.properties!.image)} dark={dark} close={() => setLooking(false)}
        step={(by) => choose(at + by)} decide={decide} other={other} correct={() => void correct()} map={() => map(here.properties!.id)} />}
    </div>
  );
}

/** The mark of a target that moves. It points where the target goes, if that is known. */
function Goes({ heading }: { heading: number | null }) {
  return (
    <svg className="goes" viewBox="-12 -12 24 24" role="img" aria-label={heading === null ? t`Moving` : t`Moving, heading ${Math.round(heading)}°`}>
      {heading === null ? <circle r="6" /> : <path d="M0 -10L6 7L0 3L-6 7Z" transform={`rotate(${heading})`} />}
    </svg>
  );
}

/** The rotated box of the target in its small picture. Its neighbours have their own pictures. */
function Box({ target }: { target: Feature }) {
  const { corners, sure } = boxAround(target);
  const points = corners.map(([east, north]) => `${east},${-north}`).join(' ');
  return (
    <svg className="boxes" viewBox={`${-CROP_M / 2} ${-CROP_M / 2} ${CROP_M} ${CROP_M}`} aria-hidden="true">
      <polygon points={points} /><polygon points={points} strokeDasharray={sure ? undefined : '6 4'} />
    </svg>
  );
}

function Crop({ id, at }: { id: string; at: number[] }) {
  const [address, setAddress] = useState<string | null>();
  const where = at.join();
  useEffect(() => {
    const end = new AbortController();
    let made: string | null = null;
    cropAddress(id, where.split(',').map(Number), end.signal).then(
      (found) => {
        made = found;
        if (end.signal.aborted) URL.revokeObjectURL(found);
        else setAddress(found);
      },
      () => end.signal.aborted || setAddress(null),
    );
    return () => {
      end.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [id, where]);
  if (address === null) return <span className="soft">{t`Its picture is being made`}</span>;
  return address ? <img alt="" draggable={false} src={address} onError={() => setAddress(null)} /> : null;
}

/** Single keys, or `ctrl+` and a letter, or the place of a key such as BracketLeft, except while the operator types or answers a question. */
export function useKeys(keys: Record<string, (event: KeyboardEvent) => void>) {
  const now = useRef(keys);
  now.current = keys;
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      const at = event.target as HTMLElement;
      const ctrl = event.ctrlKey && !event.shiftKey;
      // A list that was just used keeps the focus. It needs single keys, but none with Ctrl, and the pages are turned more often than its choices.
      const typing = at.matches(`${ctrl || /^(Page|Bracket)/.test(event.code) ? '' : 'select, '}textarea, input:not([type=checkbox], [type=range])`) || (at.matches('[type=range]') && /^(Arrow|Page|Home|End)/.test(event.key)) || document.querySelector('dialog[open]:not(.look), dialog.alone[open]');
      if (typing || (event.ctrlKey && !ctrl) || event.altKey || event.metaKey) return;
      // Enter presses the button that has the focus, but what is open already would only be opened again.
      if (event.key === 'Enter' && at.matches('button:not([aria-current=page], .side [aria-selected=true] > button, .review .pair [aria-pressed=true])')) return;
      // Space on a button that was just used would press it again.
      // On a Hebrew keyboard the letters are the ones printed beside the Hebrew ones.
      const key = /^[א-ת]$/.test(event.key) && event.code.startsWith('Key') ? event.code.slice(3) : event.key;
      const step = now.current[(ctrl ? 'ctrl+' : '') + (key.length === 1 ? key.toLowerCase() : key)] ?? (ctrl ? undefined : now.current[event.code]);
      if (!step) return;
      event.preventDefault();
      step(event);
    };
    addEventListener('keydown', press);
    return () => removeEventListener('keydown', press);
  }, []);
}
