import { StrictMode, useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { createRoot } from 'react-dom/client';
import 'maplibre-gl/dist/maplibre-gl.css';
import './style.css';
import type { Polygon } from './api';
import { AddDialog, droppedFiles, type Dropped } from './add';
import { Chat, type Talk } from './chat';
import { Dialog } from './dialog';
import { Gallery } from './gallery';
import { Home } from './home';
import { InsightsScreen } from './insights';
import { MapScreen } from './map';
import { Settings } from './settings';
import { AppContext, useKept, useLive, type App, type Question, type Screen, type Search, type Theme } from './state';

const SCREENS: { id: Screen; name: string; icon: string }[] = [
  { id: 'home', name: 'Home', icon: 'M4 11l8-7 8 7v9h-5v-6H9v6H4z' },
  { id: 'map', name: 'Map', icon: 'M4 6l5-2 6 2 5-2v14l-5 2-6-2-5 2zM9 4v14M15 6v14' },
  { id: 'gallery', name: 'Review', icon: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 17l2 2 4-5' },
  { id: 'insights', name: 'Insights', icon: 'M4 4v16h16M8 16v-4M12 16V8M16 16v-6' },
  { id: 'settings', name: 'Settings', icon: 'M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 0-4 0 2 2 0 0 0 4 0M11 17a2 2 0 1 0-4 0 2 2 0 0 0 4 0' },
];

function Whole() {
  const [screen, go] = useState<Screen>('home');
  const [imageId, setImage] = useState<string | null>(null);
  const [shipId, setShip] = useState<string | null>(null);
  const [ticked, setTicked] = useState(new Set<string>());
  const [area, setArea] = useState<Polygon | null>(null);
  const [copy, setCopy] = useKept<'yes' | 'no'>('copy', 'no');
  const [theme, setTheme] = useKept<Theme>('theme', 'system');
  const [earlier, setEarlier] = useState<Record<string, string>>({});
  const [message, setMessage] = useState('');
  const [adding, setAdding] = useState<{ dropped: Dropped[] | null } | null>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [over, setOver] = useState(false);
  const [chatting, setChatting] = useState(false);
  const [talks, setTalks] = useState<Talk[]>([]);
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

  useEffect(() => {
    if (theme === 'system') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
  }, [theme]);
  // Images that were removed cannot stay chosen.
  useEffect(() => {
    const known = new Set(live.images.map((i) => i.id));
    if (!live.images.length) return;
    setTicked((old) => ([...old].every((id) => known.has(id)) ? old : new Set([...old].filter((id) => known.has(id)))));
    setImage((old) => (old && !known.has(old) ? null : old));
    setEarlier((old) => (Object.entries(old).every((pair) => pair.every((id) => known.has(id))) ? old : Object.fromEntries(Object.entries(old).filter((pair) => pair.every((id) => known.has(id))))));
  }, [live.images]);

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
    ...live, screen, imageId, shipId, ticked, area, theme, copy: copy === 'yes', earlier,
    // While an image is processed again, its older finished job is still in the list.
    jobOf: (id) => jobs.get(id),
    go, setShip, setArea, setTheme, say, attempt, search,
    setSearch: (change) => setSearch((old) => ({ ...old, ...change })),
    setEarlier: (id, other) => setEarlier((old) => ({ ...old, [id]: other })),
    setCopy: (on) => setCopy(on ? 'yes' : 'no'),
    show: (id, ship) => { setImage(id); setShip(ship ?? null); go('map'); },
    tick: (ids, on) => setTicked((old) => { const next = new Set(old); for (const id of ids) if (on) next.add(id); else next.delete(id); return next; }),
    undo: () => { const id = live.undo(); if (id) setShip(id); },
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
      <div className={`whole${over ? ' over' : ''}${chatting ? ' chatting' : ''}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={(e) => { if (!e.relatedTarget) setOver(false); }} onDrop={drop}>
        <nav aria-label="Main">
          {SCREENS.map(({ id, name, icon }) => (
            <button key={id} aria-current={screen === id ? 'page' : undefined} onClick={() => go(id)}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d={icon} /></svg>{name}
            </button>
          ))}
          {live.status && live.status.chat !== 'none' && (
            <button aria-pressed={chatting} onClick={() => setChatting(!chatting)}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11h-9l-4 4v-4H4zM8 9h8M8 12h5" /></svg>Ask
            </button>
          )}
          <a href="/guide/index.html" target="_blank" rel="noreferrer">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 9a3 3 0 1 1 4.5 2.6c-1 .6-1.5 1.2-1.5 2.4M12 17.4v.1M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0" /></svg>Guide
          </a>
          {live.now.making_pictures > 0 && <span className="aside">Making {live.now.making_pictures} map {live.now.making_pictures === 1 ? 'picture' : 'pictures'}</span>}
        </nav>
        <main>
          {screen === 'home' && <Home />}
          {screen === 'map' && <MapScreen key={String(dark)} dark={dark} />}
          {screen === 'gallery' && <Gallery dark={dark} />}
          {screen === 'insights' && <InsightsScreen key={String(dark)} dark={dark} />}
          {screen === 'settings' && <Settings />}
        </main>
        {chatting && <Chat talks={talks} setTalks={setTalks} close={() => setChatting(false)} />}
      </div>
      {adding && <Dialog close={() => setAdding(null)}><AddDialog key={adding.dropped ? 'dropped' : 'choose'} dropped={adding.dropped} close={() => setAdding(null)} /></Dialog>}
      {question && (
        <Dialog close={() => setQuestion(null)}>
          <div className="ask">
            <h2>{question.title}</h2>
            <p>{question.about}</p>
            <div className="row"><span className="push" />
              <button autoFocus onClick={() => setQuestion(null)}>Cancel</button>
              <button className={question.harmless ? 'main' : 'bad'} onClick={() => { void attempt(question.step); setQuestion(null); }}>{question.yes}</button></div>
          </div>
        </Dialog>
      )}
      <div id="toast" role="status" className={message || live.lost ? 'on' : ''}>
        {live.lost ? 'The app is closed or does not answer. Open it again from its icon.' : message}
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

createRoot(document.getElementById('root')!).render(<StrictMode><Whole /></StrictMode>);
