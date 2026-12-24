// What all screens share: the library, the jobs and the ships, kept up to date by the service.
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { api, follow, type Image, type Job, type Now, type Orthophoto, type Polygon, type Status } from './api';

export type Screen = 'home' | 'map' | 'settings';
export type Ships = GeoJSON.FeatureCollection<GeoJSON.Point>;
export const NO_SHIPS: Ships = { type: 'FeatureCollection', features: [] };

export interface App {
  status: Status | null;
  now: Now;
  images: Image[];
  ships: Ships;
  orthophotos: Orthophoto[];
  screen: Screen;
  imageId: string | null;
  shipId: string | null;
  ticked: Set<string>;
  area: Polygon | null;
  copy: boolean;
  theme: Theme;
  jobOf: (imageId: string) => Job | undefined;
  go: (screen: Screen) => void;
  /** Opens an image on the map. */
  show: (imageId: string) => void;
  setShip: (id: string | null) => void;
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
export type Theme = 'system' | 'light' | 'dark';
export interface Question { title: string; about: string; yes: string; step: () => Promise<unknown> }

export const AppContext = createContext<App | null>(null);
export function useApp(): App {
  const app = useContext(AppContext);
  if (!app) throw new Error('outside the app');
  return app;
}

const NOTHING: Now = { jobs: [], library: -1, making_pictures: 0, locked_shapefiles: [] };

/** The live data. Images and ships are fetched again when the service says they changed. */
export function useLive(say: (message: string) => void) {
  const [now, setNow] = useState<Now>(NOTHING);
  const [images, setImages] = useState<Image[]>([]);
  const [ships, setShips] = useState<Ships>(NO_SHIPS);
  const [orthophotos, setOrthophotos] = useState<Orthophoto[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [lost, setLost] = useState(false);
  const newest = useRef(0);

  const refresh = useCallback(async () => {
    const turn = ++newest.current;
    try {
      const [images, ships, orthophotos, status] = await Promise.all([api.images(), api.ships(), api.orthophotos(), api.status()]);
      if (turn !== newest.current) return; // a later answer is on its way
      setImages(images);
      setShips(ships);
      setOrthophotos(orthophotos);
      setStatus(status);
    } catch (error) {
      if (turn === newest.current) say((error as Error).message);
    }
  }, [say]);

  useEffect(() => follow(setNow, setLost), []);
  useEffect(() => {
    if (now.library >= 0) void refresh();
  }, [now.library, now.making_pictures, refresh]);
  return { now, images, ships, orthophotos, status, lost };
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
