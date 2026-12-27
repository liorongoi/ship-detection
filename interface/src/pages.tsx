// A list that shows what fits and turns pages for the rest, because no screen may scroll (UI-1).
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { t } from './language';

interface Props<T> {
  items: T[];
  /** Height of one item, in text sizes (rem). */
  height: number;
  /** Turn to the page that holds this item. */
  at?: number;
  /** What that item is. The page turns only when this changes, and not when items come or go. */
  mark?: string | null;
  empty: ReactNode;
  /** A small button at the end of the line that turns the pages. */
  extra?: ReactNode;
  children: (item: T, index: number) => ReactNode;
}

export function Pages<T>({ items, height, at, mark, empty, extra, children }: Props<T>) {
  const host = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState(1);
  const [page, setPage] = useState(0);

  useLayoutEffect(() => {
    const list = host.current!;
    const measure = () => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      const gap = parseFloat(getComputedStyle(list).rowGap) || 0;
      setFit(Math.max(1, Math.floor((list.clientHeight + gap) / (height * rem + gap))));
    };
    measure();
    const watcher = new ResizeObserver(measure);
    watcher.observe(list);
    return () => watcher.disconnect();
  }, [height]);

  useLayoutEffect(() => {
    if (at !== undefined && at >= 0) setPage(Math.floor(at / fit));
  }, [mark === undefined ? at : mark, fit]);

  const total = Math.max(1, Math.ceil(items.length / fit));
  const shown = Math.min(page, total - 1);
  return (
    <>
      <div className="list" ref={host} style={{ gridAutoRows: `${height}rem` }}>
        {items.length ? items.slice(shown * fit, (shown + 1) * fit).map((item, i) => children(item, shown * fit + i)) : <p className="soft">{empty}</p>}
      </div>
      <div className="pages" style={{ visibility: total > 1 ? 'visible' : 'hidden' }}>
        <button disabled={shown === 0} onClick={() => setPage(shown - 1)}>{t`‹ Back`}</button>
        <span>{t`Page ${shown + 1} of ${total}`}</span>
        <button disabled={shown === total - 1} onClick={() => setPage(shown + 1)}>{t`Next ›`}</button>
        {extra}
      </div>
    </>
  );
}
