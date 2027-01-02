// A closer look at one target of the gallery: the image around it, to zoom and to move.
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Image, Target } from './api';
import { Chart } from './chart';
import { Dialog } from './dialog';
import { useKeys } from './gallery';
import { imageName } from './jobs';
import { useApp, useKept } from './state';
import { distance, kindOf, percent, REVIEW, sizeOf, VIEW } from './text';
import { t, word } from './language';

interface Props {
  target: GeoJSON.Feature<GeoJSON.Point>;
  image: Image | undefined;
  dark: boolean;
  close: () => void;
  /** To the next target, or with -1 to the one before. */
  step: (by: number) => void;
  decide: (review: Target['review']) => void;
  /** What the motion would be corrected to. */
  other: Target['motion'];
  correct: () => void;
  map: () => void;
}

export function Closer({ target, image, dark, close, step, decide, other, correct, map }: Props) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  const [view, setView] = useState<string | null>(null);
  const [auto, setAuto] = useKept<'on' | 'off'>('auto', 'off');
  const [wide, setWide] = useState(1);
  const shown = image && (view && image.views.includes(view) ? view : image.views[0]);
  const at = target.geometry.coordinates as [number, number];
  const p = target.properties!;

  useEffect(() => {
    const nothing = () => undefined;
    const made = new Chart(host.current!, dark ? 'dark' : 'light', {
      target: nothing, ais: nothing, image: nothing, found: nothing, area: nothing, line: nothing, outline: nothing,
      moved: (_, metres) => setWide(metres),
    }, at);
    setChart(made);
    return () => made.close();
  }, [dark]);
  useEffect(() => chart?.centre(at), [chart, p.id, at.join()]);
  useEffect(() => chart?.setAuto(auto === 'on'), [chart, auto]);
  useEffect(() => chart?.setPicture(image, shown ?? ''), [chart, image, shown]);
  // Only this target is marked. Its neighbours have their turn.
  const alone = useMemo(() => ({ ...app.targets, features: [target] }), [app.targets, target]);
  useEffect(() => { if (app.wakes) chart?.loadWakes(); }, [chart, app.wakes, app.targets]);
  useEffect(() => chart?.onlyWakesOf([p.id], 'target'), [chart, p.id]);
  useEffect(() => chart?.setTargets(alone, p.id), [chart, alone, p.id]);
  useEffect(() => chart?.showBoxes(app.boxes), [chart, app.boxes]);
  useEffect(() => chart?.showMarks(app.marks), [chart, app.marks]);
  useKeys({ BracketLeft: () => chart?.zoom(-1), BracketRight: () => chart?.zoom(1), h: () => app.setMarks(!app.marks) });

  const scale = [5, 10, 20, 50, 100, 200, 500, 1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5].find((m) => m / wide > 60) ?? 1e6;
  const about = [
    p.score === null ? t`drawn by hand` : percent(p.confidence ?? p.score), kindOf(app.algorithm, p.kind), sizeOf(p), app.moves && word(p.motion),
    p.removed && p.review === 'unreviewed' ? t`removed` : REVIEW[p.review as Target['review']],
  ].filter(Boolean).join(', ');
  return (
    <Dialog look close={close}>
      <div className="closer">
        <div className="row"><b className="cut">{about}</b><span className="soft cut">{image && imageName(image)}</span><button className="push" autoFocus onClick={close}>{t`Close`}</button></div>
        <div className="stage">
          <div className="chart" ref={host} role="application" aria-label={t`The image around the target. The mouse wheel zooms, dragging moves.`} />
          <div className="tools">
            <button aria-label={t`Zoom in`} title={t`Zoom in, with ]`} onClick={() => chart?.zoom(1)}>+</button>
            <button aria-label={t`Zoom out`} title={t`Zoom out, with [`} onClick={() => chart?.zoom(-1)}>−</button>
            <button title={t`Back to the target`} onClick={() => chart?.centre(at)}>{t`Target`}</button>
            <button aria-pressed={auto === 'on'} title={t`Fits the image to the part in sight, again after each zoom or move`} onClick={() => setAuto(auto === 'on' ? 'off' : 'on')}>{t`Auto`}</button>
            <button aria-pressed={app.marks} title={t`Shows or hides the marks on the targets, with H`} onClick={() => app.setMarks(!app.marks)}>{t`Marks`}</button>
            {image && image.views.length > 1 && (
              <select aria-label={t`Colours of the image`} value={shown} onChange={(e) => setView(e.target.value)}>
                {image.views.map((v) => <option key={v} value={v}>{VIEW[v]}</option>)}
              </select>
            )}
          </div>
          <div className="foot"><span>{distance(scale)}<span className="scale" style={{ display: 'block', width: scale / wide }} /></span></div>
        </div>
        <div className="row wrap">
          <button className="main" onClick={() => decide('accepted')}>{t`Accept`}</button>
          <button onClick={() => decide('declined')}>{t`Decline`}</button>
          {app.moves && <button title={t`Corrects the motion, and accepts the target`} onClick={correct}>{t`Mark as ${word(other)}`}</button>}
          <button onClick={map}>{t`Show on the map`}</button>
          <span className="soft wide"><kbd>Ctrl</kbd> {t`boxes`} <kbd>H</kbd> {t`marks`}</span>
          <span className="push" />
          <button onClick={() => step(-1)}>{t`‹ Previous`}</button>
          <button onClick={() => step(1)}>{t`Next ›`}</button>
        </div>
      </div>
    </Dialog>
  );
}
