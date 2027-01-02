// A map for drawing one area, and for showing where images lie.
import { useEffect, useRef, useState } from 'react';
import { api, type FoundImage, type Polygon } from './api';
import { Chart } from './chart';
import { useApp } from './state';
import { t } from './language';

interface Outlines {
  images: Pick<FoundImage, 'id' | 'footprint'>[];
  ticked: Set<string>;
  /** The image under the pointer in the list beside the map. */
  pointed: string | null;
  point: (id: string) => void;
}

interface Props {
  area: Polygon | null;
  set: (area: Polygon | null) => void;
  /** Whether it may stay without an area. */
  optional: boolean;
  dark: boolean;
  /** Where images lie, for a screen that lists them. The area is then the smaller matter. */
  outlines?: Outlines;
}

export function AreaMap({ area, set, optional, dark, outlines }: Props) {
  const app = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<Chart | null>(null);
  const [drawing, draw] = useState(!area && !outlines);
  const heard = useRef({ set, point: outlines?.point });
  heard.current = { set, point: outlines?.point };
  useEffect(() => {
    const none = () => undefined;
    const made = new Chart(host.current!, dark ? 'dark' : 'light', { target: none, ais: none, image: none, found: (id) => heard.current.point?.(id), line: none, outline: none, moved: none, area: (drawn) => { heard.current.set(drawn); draw(false); } });
    if (area) made.showArea(area);
    setChart(made);
    return () => made.close();
  }, [dark]);
  useEffect(() => chart?.setTool(drawing ? 'area' : 'move', area), [chart, drawing, area]);
  useEffect(() => { if (outlines) chart?.setFound(outlines.images, outlines.ticked, outlines.pointed); }, [chart, outlines?.images, outlines?.ticked, outlines?.pointed]);
  const any = !!outlines?.images.length;
  useEffect(() => { if (any && !area) chart?.showAll(outlines!.images); }, [chart, any]);
  useEffect(() => {
    const image = outlines?.images.find((one) => one.id === outlines.pointed);
    if (image) chart?.revealOutline(image);
  }, [chart, outlines?.pointed]);
  const load = () => app.attempt(async () => {
    const [path] = await api.choose('area');
    if (!path) return;
    const loaded = (await api.loadArea(path)).area as unknown as Polygon;
    set(loaded); draw(false); chart?.showArea(loaded);
  });
  return (
    <div className="stage">
      <div className="chart" ref={host} role="application" aria-label={t`Map. Arrow keys move, plus and minus zoom.`} />
      <div className="tools">
        <button aria-pressed={!drawing} onClick={() => draw(false)}>{t`Move`}</button>
        <button aria-pressed={drawing} onClick={() => draw(true)}>{area ? t`Draw another area` : t`Draw the area`}</button>
        <button onClick={load}>{t`From a file`}</button>
        {app.area && app.area !== area && <button onClick={() => { set(app.area); draw(false); chart?.showArea(app.area!); }}>{t`The area drawn in Review`}</button>}
        {area && optional && <button onClick={() => set(null)}>{t`Anywhere`}</button>}
        <button aria-label={t`Zoom in`} onClick={() => chart?.zoom(1)}>+</button><button aria-label={t`Zoom out`} onClick={() => chart?.zoom(-1)}>−</button>
      </div>
      {(drawing || !outlines) && <div className="foot">{drawing ? t`Drag for a rectangle, or click corner by corner and double-click to finish.` : area ? t`Only images of this area are taken.` : t`Images of any place are taken.`}</div>}
    </div>
  );
}
