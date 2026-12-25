// A closer look at one ship of the gallery: the image around it, to zoom and to move.
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Image, Ship } from './api';
import { Chart } from './chart';
import { Dialog, useCtrl } from './dialog';
import { imageName } from './jobs';
import { useApp, useKept } from './state';
import { percent, REVIEW, VIEW } from './text';

interface Props {
  ship: GeoJSON.Feature<GeoJSON.Point>;
  image: Image | undefined;
  dark: boolean;
  close: () => void;
  /** To the next ship, or with -1 to the one before. */
  step: (by: number) => void;
  decide: (review: Ship['review']) => void;
  /** What the motion would be corrected to. */
  other: Ship['motion'];
  correct: () => void;
  map: () => void;
}

export function Closer({ ship, image, dark, close, step, decide, other, correct, map }: Props) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  const [view, setView] = useState<string | null>(null);
  const [auto, setAuto] = useKept<'on' | 'off'>('auto', 'off');
  const [metres, setMetres] = useState(1);
  const boxes = useCtrl();
  const shown = image && (view && image.views.includes(view) ? view : image.views[0]);
  const at = ship.geometry.coordinates as [number, number];
  const p = ship.properties!;

  useEffect(() => {
    const nothing = () => undefined;
    const made = new Chart(host.current!, dark ? 'dark' : 'light', {
      ship: nothing, ais: nothing, image: nothing, found: nothing, area: nothing, line: nothing,
      moved: (_, wide) => setMetres(wide),
    }, at);
    setChart(made);
    return () => made.close();
  }, [dark]);
  useEffect(() => chart?.centre(at), [chart, p.id, at.join()]);
  useEffect(() => chart?.setAuto(auto === 'on'), [chart, auto]);
  useEffect(() => chart?.setPicture(image, shown ?? ''), [chart, image, shown]);
  // Other images show the same water on another day.
  const ships = useMemo(() => ({ ...app.ships, features: app.ships.features.filter((f) => f.properties!.image === p.image) }), [app.ships, p.image]);
  useEffect(() => chart?.setShips(ships, p.id), [chart, ships, p.id]);
  useEffect(() => chart?.loadWakes(), [chart, app.ships]);
  useEffect(() => chart?.onlyWakesOf(p.image), [chart, p.image]);
  useEffect(() => chart?.showBoxes(boxes), [chart, boxes]);

  const scale = [5, 10, 20, 50, 100, 200, 500, 1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5].find((m) => m / metres > 60) ?? 1e6;
  const about = [
    p.score === null ? 'drawn by hand' : percent(p.confidence ?? p.score), p.length && `${Math.round(p.length)} m`, p.motion,
    p.removed && p.review === 'unreviewed' ? 'removed' : REVIEW[p.review as Ship['review']],
  ].filter(Boolean).join(', ');
  return (
    <Dialog look close={close}>
      <div className="closer">
        <div className="row"><b className="cut">{about}</b><span className="soft cut">{image && imageName(image)}</span><button className="push" autoFocus onClick={close}>Close</button></div>
        <div className="stage">
          <div className="chart" ref={host} role="application" aria-label="The image around the ship. The mouse wheel zooms, dragging moves." />
          <div className="tools">
            <button aria-label="Zoom in" title="Zoom in" onClick={() => chart?.zoom(1)}>+</button>
            <button aria-label="Zoom out" title="Zoom out" onClick={() => chart?.zoom(-1)}>−</button>
            <button title="Back to the ship" onClick={() => chart?.centre(at)}>Ship</button>
            <button aria-pressed={auto === 'on'} title="Fits the image to the part in sight, again after each zoom or move" onClick={() => setAuto(auto === 'on' ? 'off' : 'on')}>Auto</button>
            {image && image.views.length > 1 && (
              <select aria-label="Colours of the image" value={shown} onChange={(e) => setView(e.target.value)}>
                {image.views.map((v) => <option key={v} value={v}>{VIEW[v]}</option>)}
              </select>
            )}
          </div>
          <div className="foot"><span>{scale < 1000 ? `${scale} m` : `${scale / 1000} km`}<span className="scale" style={{ display: 'block', width: scale / metres }} /></span></div>
        </div>
        <div className="row wrap">
          <button className="main" onClick={() => decide('accepted')}>Accept</button>
          <button onClick={() => decide('declined')}>Decline</button>
          <button title="Corrects the motion, and accepts the ship" onClick={correct}>Mark as {other}</button>
          <button onClick={map}>Show on the map</button>
          <span className="soft wide">Hold <kbd>Ctrl</kbd> for the boxes</span>
          <span className="push" />
          <button onClick={() => step(-1)}>‹ Previous</button>
          <button onClick={() => step(1)}>Next ›</button>
        </div>
      </div>
    </Dialog>
  );
}
