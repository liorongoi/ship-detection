import { StrictMode, useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { createRoot } from 'react-dom/client';
import 'maplibre-gl/dist/maplibre-gl.css';
import './style.css';
import { LOST, shared, signedIn, type Polygon } from './api';
import { AddDialog, droppedFiles, type Dropped } from './add';
import { CatalogScreen } from './catalog';
import { useTalking } from './chat';
import { Ask, Dialog, useCtrl } from './dialog';
import { Alerts } from './alerts';
import { Home } from './home';
import { InsightsScreen } from './insights';
import { JobsScreen } from './jobs-screen';
import { Picker } from './pick';
import { Review } from './review';
import { Settings } from './settings';
import { APP } from './text';
import { AppContext, useKept, useLive, type App, type Question, type Screen, type Search, type Theme, type View } from './state';
import { finds, many, rtl, t } from './language';

const SCREENS: { id: Screen; name: string; icon: string }[] = [
  { id: 'home', name: t`Home`, icon: 'M4 11l8-7 8 7v9h-5v-6H9v6H4z' },
  { id: 'jobs', name: t`Jobs`, icon: 'M12 3a9 9 0 1 0 9 9M12 8a4 4 0 1 0 4 4M12 12l8-8M20 4v4M20 4h-4' },
  { id: 'catalog', name: t`Catalog`, icon: 'M12 3c4.400 0 8 1.300 8 3s-3.600 3-8 3-8-1.300-8-3 3.600-3 8-3M4 6v6c0 1.700 3.600 3 8 3s8-1.300 8-3V6M4 12v6c0 1.700 3.600 3 8 3s8-1.300 8-3v-6' },
  { id: 'review', name: t`Review`, icon: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 17l2 2 4-5' },
  { id: 'insights', name: t`Insights`, icon: 'M4 4v16h16M8 16v-4M12 16V8M16 16v-6' },
  { id: 'settings', name: t`Settings`, icon: 'M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 0-4 0 2 2 0 0 0 4 0M11 17a2 2 0 1 0-4 0 2 2 0 0 0 4 0' },
];

function Whole() {
  const [screen, go] = useState<Screen>('home');
  const [view, setView] = useState<View>('gallery');
  const [jobId, chooseJob] = useState<string | null>(null);
  const [imageId, setImage] = useState<string | null>(null);
  const [single, setSingle] = useState(false);
  const [card, setCard] = useState(true);
  const [targetId, setTarget] = useState<string | null>(null);
  const [ticked, setTicked] = useState(new Set<string>());
  const [area, setArea] = useState<Polygon | null>(null);
  const [copy, setCopy] = useKept<'yes' | 'no'>('copy', 'no');
  const [theme, setTheme] = useKept<Theme>('theme', 'system');
  const [away, setAway] = useKept<string>('folded', '[]');
  const folded = useMemo(() => new Set<string>(JSON.parse(away)), [away]);
  const fold = (id: string, on: boolean) => { const next = new Set(folded); if (on) next.add(id); else next.delete(id); setAway(JSON.stringify([...next])); };
  const [earlier, setEarlier] = useState<Record<string, string>>({});
  const [message, setMessage] = useState('');
  const [adding, setAdding] = useState<{ dropped: Dropped[] | null } | null>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [over, setOver] = useState(false);
  const [boxes, setBoxes] = useState(false);
  const [marks, setMarks] = useState(true);
  // With the marks hidden the boxes cannot be seen, so Ctrl brings both.
  useCtrl(() => { setBoxes(!marks || !boxes); setMarks(true); });
  const talking = useTalking(imageId);
  const quiet = useRef(0);
  const [search, setSearch] = useState<Search>(() => ({
    open: false, start: day(30), end: day(0), satellites: ['S1', 'S2'], cloud: 40, found: null, ticked: new Set(), pointed: null, busy: false,
  }));

  const say = useCallback((text: string) => {
    setMessage(text);
    clearTimeout(quiet.current);
    quiet.current = window.setTimeout(() => setMessage(''), 6000);
  }, []);
  const live = useLive(say);
  const jobs = useMemo(() => new Map(live.now.jobs.map((job) => [job.image_id, job])), [live.now.jobs]);
  const dark = useDark(theme);
  const unseen = live.workflows.reduce((sum, one) => sum + one.counts.unseen, 0);

  // A popover lies above a dialog that is open, where a problem would not be seen otherwise.
  const toast = useRef<HTMLDivElement>(null);
  useEffect(() => {
    toast.current!.hidePopover();
    if (message || live.lost) toast.current!.showPopover();
  }, [message, live.lost]);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  }, [dark]);
  // Another algorithm has another library, and other words for all that is on the page.
  useEffect(() => { if (finds && live.status && live.status.algorithm?.name !== finds.name) location.reload(); }, [live.status]);
  // Images that were removed cannot stay chosen.
  useEffect(() => {
    const known = new Set(live.images.map((i) => i.id));
    if (!live.images.length) return;
    setTicked((old) => ([...old].every((id) => known.has(id)) ? old : new Set([...old].filter((id) => known.has(id)))));
    if (imageId && !known.has(imageId)) { setImage(null); setSingle(false); setTarget(null); }
    setEarlier((old) => (Object.entries(old).every((pair) => pair.every((id) => known.has(id))) ? old : Object.fromEntries(Object.entries(old).filter((pair) => pair.every((id) => known.has(id))))));
  }, [live.images]);

  // Nor can a job that was deleted.
  useEffect(() => { if (jobId && !live.groups.some((g) => g.id === jobId)) chooseJob(null); }, [live.groups]);
  // An image that is moved to another job takes the screen along.
  const open = live.images.find((i) => i.id === imageId);
  const its = open && (open.group_id ?? '');
  useEffect(() => { if (its !== undefined && jobId !== null && its !== jobId) chooseJob(its); }, [its]);
  const jobImages = useMemo(() => (jobId === null ? live.images : live.images.filter((i) => (i.group_id ?? '') === jobId)), [live.images, jobId]);
  /** What was under review when a workflow opened its results by itself. Review goes back to it. */
  const left = useRef<{ during: string; jobId: string | null; imageId: string | null; single: boolean; targetId: string | null }>(null);
  const setJob = (id: string | null) => { left.current = null; chooseJob(id); setImage(null); setSingle(false); setTarget(null); setCard(true); };
  const review = (next: View = view, id?: string | null) => { if (id !== undefined) setJob(id); setView(next); go('review'); };
  const openJob = (id: string, byItself?: boolean) => {
    const place = left.current ?? (screen === 'review' ? { jobId, imageId, single, targetId } : null);
    if (id !== jobId) { setJob(id); left.current = byItself && place ? { ...place, during: id } : null; }
    go('jobs');
  };
  const visit = (next: Screen) => {
    const place = left.current;
    if (next === 'review' && place) {
      left.current = null;
      if (place.during === jobId && !imageId) { chooseJob(place.jobId); setImage(place.imageId); setSingle(place.single); setTarget(place.targetId); }
    }
    go(next);
  };
  const pick = (id: string | null) => {
    setImage(id); setSingle(!!id); setTarget(null); setCard(true);
  };

  const attempt = async (step: () => Promise<unknown>) => {
    try {
      await step();
      return true;
    } catch (error) {
      say((error as Error).message);
      return false;
    }
  };
  const app: App = {
    ...live, algorithm: live.status?.algorithm ?? null, moves: !!live.status?.algorithm?.features.includes('motion'), wakes: !!live.status?.algorithm?.features.includes('wakes'), folded, fold, screen, imageId, targetId, ticked, area, theme, copy: copy === 'yes', earlier,
    // While an image is processed again, its older finished job is still in the list.
    jobOf: (id) => jobs.get(id),
    go, jobId, jobImages, setJob, view, review, single, pick, openJob, setTarget, card, setCard, boxes, marks, setMarks, setArea, setTheme, say, attempt, search,
    setSearch: (change) => setSearch((old) => ({ ...old, ...change })),
    setEarlier: (id, other) => setEarlier((old) => ({ ...old, [id]: other })),
    setCopy: (on) => setCopy(on ? 'yes' : 'no'),
    show: (id, target, within) => {
      if (within) { setImage(id); if (id !== imageId) setCard(true); }
      else {
        if (live.groups.length) chooseJob(live.images.find((i) => i.id === id)?.group_id ?? '');
        pick(id);
      }
      setTarget(target ?? null); setView('map'); go('review');
    },
    tick: (ids, on) => setTicked((old) => { const next = new Set(old); for (const id of ids) if (on) next.add(id); else next.delete(id); return next; }),
    undo: () => { const id = live.undo(); if (id) setTarget(id); },
    add: () => setAdding({ dropped: null }),
    confirm: setQuestion,
  };

  const drop = async (event: DragEvent) => {
    event.preventDefault();
    setOver(false);
    if (adding?.dropped) return;
    const dropped = await droppedFiles(event.dataTransfer);
    if (dropped.length) setAdding({ dropped });
  };

  return (
    <AppContext value={app}>
      <div className={`whole${over ? ' over' : ''}`} data-drop={t`Drop images here`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={(e) => { if (!e.relatedTarget) setOver(false); }} onDrop={drop}>
        <nav aria-label={t`Main`}>
          <img src="/logo.png" alt="" />
          {SCREENS.map(({ id, name, icon }) => (
            <button key={id} aria-current={screen === id ? 'page' : undefined} onClick={() => visit(id)}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d={icon} /></svg>{name}
              {id === 'jobs' && unseen > 0 && <i className="new" title={t`${unseen} new results`}>{unseen > 99 ? '99+' : unseen}</i>}
            </button>
          ))}
          <a href={`/guide/${rtl ? 'he/' : ''}index.html`} target="_blank" rel="noreferrer">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 9a3 3 0 1 1 4.5 2.6c-1 .6-1.5 1.2-1.5 2.4M12 17.4v.1M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0" /></svg>{t`Guide`}
          </a>
          {live.now.making_pictures > 0 && <span className="aside">{t`Making ${many(live.now.making_pictures, 'map picture')}`}</span>}
          {live.status && <span className="version" title={`${APP} ${live.status.version}`}>v{live.status.version}</span>}
        </nav>
        <main>
          {screen === 'home' && <Home />}
          {screen === 'jobs' && <JobsScreen dark={dark} />}
          {screen === 'review' && <Review dark={dark} />}
          {screen === 'catalog' && <CatalogScreen dark={dark} />}
          {screen === 'insights' && <InsightsScreen key={String(dark)} dark={dark} talking={talking} />}
          {screen === 'settings' && <Settings />}
        </main>
      </div>
      <Alerts quiet={!!adding || !!question} />
      {adding && <Dialog close={() => setAdding(null)}><AddDialog key={adding.dropped ? 'dropped' : 'choose'} dropped={adding.dropped} close={() => setAdding(null)} /></Dialog>}
      {shared && <Picker />}
      {question && (
        <Dialog close={() => setQuestion(null)}>
          <Ask question={question} close={() => setQuestion(null)} yes={(answer) => { void attempt(() => question.step(answer)); setQuestion(null); }} />
        </Dialog>
      )}
      <div id="toast" ref={toast} popover="manual" role="status" className={message || live.lost ? 'on' : ''}>
        {live.lost ? (shared ? LOST : t`The app is closed or does not answer. Open it again from its icon.`) : message}
      </div>
    </AppContext>
  );
}

const day = (ago: number) => new Date(Date.now() - ago * 864e5).toISOString().slice(0, 10);

function useDark(theme: Theme): boolean {
  const query = useMemo(() => matchMedia('(prefers-color-scheme: dark)'), []);
  const [system, setSystem] = useState(query.matches);
  useEffect(() => {
    const change = () => setSystem(query.matches);
    query.addEventListener('change', change);
    return () => query.removeEventListener('change', change);
  }, [query]);
  return theme === 'system' ? system : theme === 'dark';
}

/** A server that is opened without a personal link tells nothing about what is on it. */
const Closed = () => <div className="closed"><img src="/logo.png" alt="" /><h1>{APP}</h1><p>{t`Open the app with your personal link. Your administrator can give you one.`}</p></div>;

createRoot(document.getElementById('root')!).render(<StrictMode>{shared && !signedIn ? <Closed /> : <Whole />}</StrictMode>);
