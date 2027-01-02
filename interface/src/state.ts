// What all screens share: the library, the jobs and the targets, kept up to date by the service.
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { api, follow, type AisLayer, type Algorithm, type FoundImage, type Group, type Image, type Job, type Now, type Orthophoto, type Polygon, type Source, type Target, type Status, type Workflow } from './api';
import { many, t, word } from './language';

export type Screen = 'home' | 'jobs' | 'catalog' | 'review' | 'insights' | 'settings';
/** How Review shows its targets: as small pictures, or in their image on the map. */
export type View = 'gallery' | 'map';
export type Targets = GeoJSON.FeatureCollection<GeoJSON.Point>;
export const NO_TARGETS: Targets = { type: 'FeatureCollection', features: [] };

export interface App {
  status: Status | null;
  /** The plug-in in use. */
  algorithm: Algorithm | null;
  /** Whether it tells what moves. Without that, nothing is said about motion. */
  moves: boolean;
  /** Whether it looks for wakes, so its targets are ships. */
  wakes: boolean;
  now: Now;
  images: Image[];
  /** What the screens call jobs, the newest first. */
  groups: Group[];
  /** What jobs do by themselves, the newest first. */
  workflows: Workflow[];
  /** Opens a job on the Jobs screen. */
  openJob: (id: string, byItself?: boolean) => void;
  /** Those whose images are folded away in the lists. The empty name stands for the images in none. */
  folded: Set<string>;
  fold: (id: string, away: boolean) => void;
  targets: Targets;
  orthophotos: Orthophoto[];
  /** Maps to compare images with, and heights of the land. */
  sources: Source[];
  aisLayers: AisLayer[];
  /** Where AIS targets should be in the images. */
  ais: Targets;
  screen: Screen;
  /** The job that Jobs, Review and Insights are about. Null for all of them, and empty for the images in none. */
  jobId: string | null;
  /** Its images. */
  jobImages: Image[];
  setJob: (id: string | null) => void;
  view: View;
  /** Opens Review, also for another job. */
  review: (view?: View, jobId?: string | null) => void;
  /** Whether the gallery shows only the chosen image, and not its whole job. */
  single: boolean;
  /** Chooses an image in Review, or with null its whole job. */
  pick: (imageId: string | null) => void;
  imageId: string | null;
  targetId: string | null;
  ticked: Set<string>;
  area: Polygon | null;
  copy: boolean;
  /** Sentinel-1 images to the earlier image that the operator chose for them (DET-5). */
  earlier: Record<string, string>;
  setEarlier: (imageId: string, earlierId: string) => void;
  search: Search;
  setSearch: (change: Partial<Search>) => void;
  theme: Theme;
  jobOf: (imageId: string) => Job | undefined;
  go: (screen: Screen) => void;
  /** Opens an image on the map, and perhaps one of its targets. From within Review the job stays as it was chosen. */
  show: (imageId: string, targetId?: string, within?: boolean) => void;
  /** Saves a decision for targets at once, and remembers how to undo it. */
  decide: (ids: string[], review: Target['review']) => void;
  /** Corrects whether these targets move, which also counts as a review. */
  correct: (ids: string[], motion: Target['motion']) => Promise<boolean>;
  undo: () => void;
  canUndo: boolean;
  setTarget: (id: string | null) => void;
  /** Whether the window about the image is open on the map. Choosing an image opens it again. */
  card: boolean;
  setCard: (open: boolean) => void;
  /** Whether the boxes of the targets are shown. Ctrl switches them, on every screen. */
  boxes: boolean;
  /** Whether the marks are shown. They may cover a small target. */
  marks: boolean;
  setMarks: (on: boolean) => void;
  tick: (ids: string[], on: boolean) => void;
  setArea: (area: Polygon | null) => void;
  setCopy: (copy: boolean) => void;
  setTheme: (theme: Theme) => void;
  say: (message: string) => void;
  /** Runs a step, and shows the reason if it fails. */
  attempt: (step: () => Promise<unknown>) => Promise<boolean>;
  add: () => void;
  confirm: (question: Question) => void;
}
/** The online search. It is kept while other screens are open. */
export interface Search {
  open: boolean;
  start: string;
  end: string;
  satellites: ('S1' | 'S2')[];
  cloud: number;
  found: FoundImage[] | null;
  ticked: Set<string>;
  pointed: string | null;
  busy: boolean;
}
export type Theme = 'system' | 'light' | 'dark';
export interface Question {
  title: string; about: string; yes: string;
  /** A name to type, and what is there at first. */
  name?: string;
  /** Something that can be done along with it. */
  also?: string;
  /** One of these has to be chosen. */
  choices?: string[];
  step: (answer: Answer) => Promise<unknown>;
}
export interface Answer { name: string; also: boolean; choice: number }

export const AppContext = createContext<App | null>(null);
export function useApp(): App {
  const app = useContext(AppContext);
  if (!app) throw new Error('outside the app');
  return app;
}

const NOTHING: Now = { jobs: [], library: -1, catalog: 0, making_pictures: 0, downloads: [], locked_shapefiles: [] };

/** The live data. Images and targets are fetched again when the service says they changed. */
export function useLive(say: (message: string) => void) {
  const [now, setNow] = useState<Now>(NOTHING);
  const [images, setImages] = useState<Image[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [targets, setTargets] = useState<Targets>(NO_TARGETS);
  const [orthophotos, setOrthophotos] = useState<Orthophoto[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [aisLayers, setAisLayers] = useState<AisLayer[]>([]);
  const [ais, setAis] = useState<Targets>(NO_TARGETS);
  const [status, setStatus] = useState<Status | null>(null);
  const [lost, setLost] = useState(false);
  const newest = useRef(0);
  const failed = useRef(0); // tries since the last answer
  const again = useRef(0);

  const refresh = useCallback(async () => {
    const turn = ++newest.current;
    clearTimeout(again.current);
    try {
      const [images, groups, targets, orthophotos, status, aisLayers, ais, sources, workflows] = await Promise.all([api.images(), api.groups(), api.targets(), api.orthophotos(), api.status(), api.aisLayers(), api.aisTargets(), api.sources(), api.workflows()]);
      if (turn !== newest.current) return; // a later answer is on its way
      failed.current = 0;
      setImages(images);
      setGroups(groups);
      setWorkflows(workflows);
      setTargets(targets);
      setOrthophotos(orthophotos);
      setSources(sources);
      setStatus(status);
      setAisLayers(aisLayers);
      setAis(ais);
    } catch (error) {
      if (turn !== newest.current) return;
      if (!failed.current) say((error as Error).message); // once, and not at each new try
      failed.current += 1;
      // Without another try the lists would stay as they are until something changes in the service.
      again.current = window.setTimeout(() => void refresh(), Math.min(1000 * 2 ** (failed.current - 1), 30_000));
    }
  }, [say]);
  useEffect(() => () => { newest.current += 1; clearTimeout(again.current); }, []);

  const latest = useRef(targets);
  latest.current = targets;
  const undone = useRef<{ ids: string[]; step: () => void }[]>([]);
  const [canUndo, setCanUndo] = useState(false);
  const line = useRef(Promise.resolve()); // quick decisions reach the service in their order
  /** Shows the decision at once. The service's answer replaces it a moment later. */
  const save = useCallback((wanted: Map<string, Target['review']>) => {
    const before = new Map<string, Target['review']>();
    latest.current = {
      ...latest.current,
      features: latest.current.features.map((f) => {
        const review = wanted.get(f.properties!.id);
        if (!review) return f;
        before.set(f.properties!.id, f.properties!.review);
        return { ...f, properties: { ...f.properties, review } };
      }),
    };
    setTargets(latest.current);
    newest.current += 1; // an answer that is under way does not know this decision
    clearTimeout(again.current); // the list is read again after the decision
    line.current = line.current.then(async () => {
      try {
        for (const review of new Set(wanted.values())) await api.decide([...wanted].filter(([, r]) => r === review).map(([id]) => id), review);
      } catch (error) {
        say((error as Error).message);
      }
      await refresh();
    });
    return before;
  }, [refresh, say]);
  const decide = useCallback((ids: string[], review: Target['review']) => {
    const before = save(new Map(ids.map((id) => [id, review])));
    undone.current.push({ ids: [...before.keys()], step: () => save(before) });
    setCanUndo(true);
  }, [save]);
  const correct = useCallback(async (ids: string[], motion: Target['motion']): Promise<boolean> => {
    let before: Awaited<ReturnType<typeof api.setMotion>> = [];
    const run = (step: () => Promise<void>) => {
      const done = line.current.then(step).then(() => true, (error) => { say((error as Error).message); return false; });
      line.current = done.then(refresh);
      return done;
    };
    if (!(await run(async () => { before = await api.setMotion(ids, motion); }))) return false;
    undone.current.push({
      ids,
      step: () => void run(() => api.takeMotionBack(before)),
    });
    setCanUndo(true);
    say(ids.length > 1 ? t`Marked as ${word(motion)}, and accepted (${many(ids.length, 'target')}).` : t`Marked as ${word(motion)}, and accepted.`);
    return true;
  }, [refresh, say]);
  /** Returns the target to go back to. */
  const undo = useCallback((): string | null => {
    const last = undone.current.pop();
    setCanUndo(undone.current.length > 0);
    if (!last) return null;
    last.step();
    say(last.ids.length === 1 ? t`Undone for one target.` : t`Undone for ${many(last.ids.length, 'target')}.`);
    return last.ids[0] ?? null;
  }, [say]);

  useEffect(() => follow(setNow, setLost), []);
  useEffect(() => {
    if (now.library >= 0) void refresh();
  }, [now.library, now.making_pictures, refresh]);
  return { now, images, groups, workflows, targets, orthophotos, sources, aisLayers, ais, status, lost, decide, correct, undo, canUndo };
}

/** A choice that this browser remembers. */
export function useKept<T extends string>(key: string, start: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(() => (localStorage.getItem(key) as T | null) ?? start);
  const keep = useCallback((next: T) => {
    localStorage.setItem(key, next);
    setValue(next);
  }, [key]);
  return [value, keep];
}
