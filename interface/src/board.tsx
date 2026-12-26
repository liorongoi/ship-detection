// The numbers behind an answer of the chat, as a chart and a table over the map.
import { useEffect, useState } from 'react';
import type { ChatTable } from './api';
import { imageName } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { t } from './language';

const MOST_NAMES = 12; // under the columns of the chart
type Cell = ChatTable['rows'][number][number];

export function Board({ tables, close }: { tables: ChatTable[]; close: () => void }) {
  const app = useApp();
  const [at, setAt] = useState(0);
  const [view, setView] = useState<'chart' | 'table'>('chart'); // where both do not fit
  useEffect(() => setAt(0), [tables]);
  const table = tables[at] ?? tables[0]!;
  // The records know an image by its long product name.
  const images = new Map(app.images.map((image) => [image.name, imageName(image)]));
  const say = (cell: Cell) => (cell === null ? '–' : typeof cell === 'number' ? cell.toLocaleString('en') : images.get(cell) ?? cell);
  const columns = { gridTemplateColumns: `minmax(0, ${table.columns[0] === 'Image' ? 3.2 : 1.6}fr) ${table.columns.slice(1).map((name) => (name === 'Image' ? 'minmax(0, 3.2fr)' : 'minmax(0, 1fr)')).join(' ')}` };
  return (
    <section className="board" aria-label={t`Numbers behind the answer`} data-view={table.chart.length ? view : 'table'}>
      <div className="row">
        <h2 className="cut" title={table.title}>{table.title}</h2>
        {table.note && <span className="soft">{table.note}</span>}
        <button className="push" onClick={close}>{t`Back to the map`}</button>
      </div>
      {tables.length > 1 && <div className="row wrap" role="group" aria-label={t`Tables of this answer`}>{tables.map((t, i) => <button key={i} aria-pressed={t === table} onClick={() => setAt(i)}>{t.title}</button>)}</div>}
      {table.chart.length > 0 && (
        <div className="row which" role="group" aria-label={t`View`}>
          {(['chart', 'table'] as const).map((v) => <button key={v} aria-pressed={v === view} onClick={() => setView(v)}>{v === 'chart' ? t`Chart` : t`Table`}</button>)}
        </div>
      )}
      {table.chart.length > 0 && <Columns table={table} say={say} />}
      <div className="numbers" role="table" aria-label={table.title}>
        <div className="line head" role="row" style={columns}>{table.columns.map((name) => <span key={name} role="columnheader">{name}</span>)}</div>
        <Pages key={`${at} ${table.title}`} items={table.rows} height={2} empty={t`Nothing was found.`}>
          {(row, i) => <div className="line" role="row" key={i} style={columns}>{row.map((cell, n) => <span key={n} role={n ? 'cell' : 'rowheader'} className="cut" title={say(cell)}>{say(cell)}</span>)}</div>}
        </Pages>
      </div>
    </section>
  );
}

/** One column for each row of the table. Two numbers, such as moving and standing, stand on each other. */
function Columns({ table, say }: { table: ChatTable; say: (cell: Cell) => string }) {
  const parts = (row: Cell[]) => table.chart.map((c) => Number(row[c] ?? 0));
  const sum = (row: Cell[]) => parts(row).reduce((a, b) => a + b, 0);
  const most = Math.max(...table.rows.map(sum)) || 1;
  const each = Math.ceil(table.rows.length / MOST_NAMES);
  const names = table.chart.map((c) => table.columns[c]!);
  return (
    <figure className="piles">
      <figcaption className="row soft">{names.map((name, i) => <span key={name} className="row"><i className={i ? 'dot' : 'dot radar'} />{name}</span>)}</figcaption>
      <div role="img" aria-label={`${table.title}: ${table.rows.map((row) => `${say(row[0]!)} ${table.chart.map((c) => say(row[c]!)).join(t` and `)}`).join(', ')}`}>
        {table.rows.map((row, i) => (
          <div key={i} title={`${say(row[0]!)}: ${table.chart.map((c, n) => `${names[n]} ${say(row[c]!)}`).join(', ')}`}>
            <b>{each > 1 ? '' : table.chart.every((c) => row[c] === null) ? '–' : say(Math.round(sum(row) * 10) / 10)}</b>
            <span className="pile">{parts(row).map((value, n) => <i key={n} style={{ height: `${(value / most) * 100}%` }} />)}</span>
            <small>{i % each ? '' : say(row[0]!)}</small>
          </div>
        ))}
      </div>
    </figure>
  );
}
