// Adding an AIS file: the app suggests what the columns mean, and the operator checks it (AIS-2, AIS-3).
import { useEffect, useRef, useState } from 'react';
import { api, type AisColumns, type AisFile } from './api';
import { useApp } from './state';
import { many, t, word } from './language';

const MEANING: [keyof AisColumns, string][] = [
  ['mmsi', t`Target number (MMSI)`], ['time', t`Time`], ['lat', t`Latitude`], ['lon', t`Longitude`], ['speed', t`Speed, knots`], ['course', t`Course, degrees`], ['length', t`Length, metres`],
];
const ZONES = Array.from({ length: 27 }, (_, i) => i - 12);

export function AisDialog({ path, close }: { path: string; close: () => void }) {
  const app = useApp();
  const box = useRef<HTMLDialogElement>(null);
  const [file, setFile] = useState<AisFile | null>(null);
  const [zone, setZone] = useState('');
  const [dayFirst, setDayFirst] = useState(true);
  const [busy, setBusy] = useState(false);

  const look = async (columns: AisColumns | null, order = dayFirst) => {
    if (!(await app.attempt(async () => setFile(await api.lookAtAis(path, columns, order)))) && !columns) close();
  };
  useEffect(() => { box.current!.showModal(); void look(null); }, []);
  const add = async () => {
    setBusy(true);
    const done = await app.attempt(async () => {
      const layer = await api.addAis({ path, columns: file!.columns, minutes_from_utc: zone === '' ? null : Number(zone) * 60, day_first: dayFirst });
      app.say(t`${many(layer.targets, 'AIS target')} added. They are compared with your images now.`);
    });
    setBusy(false);
    if (done) close();
  };
  const columns = file?.columns;
  const missing = !columns ? t`Reading the file` : !file.has_places && !(columns.lat && columns.lon) ? t`Choose latitude and longitude`
    : columns.time && !columns.mmsi ? t`Choose the target number` : columns.time && !file.zone_known && zone === '' ? t`Choose the time zone` : '';

  return (
    <dialog ref={box} onCancel={(e) => { e.preventDefault(); if (!busy) close(); }}>
      <div className="ask">
        <h2>{t`Add AIS`}</h2>
        <span className="soft cut" title={path}>{path}</span>
        {file && <>
          <div className="columns">
            {MEANING.filter(([what]) => !file.has_places || (what !== 'lat' && what !== 'lon')).map(([what, name]) => (
              <label key={what}>{name}
                <select aria-label={name} value={columns![what] ?? ''} onChange={(e) => look({ ...columns!, [what]: e.target.value || null })}>
                  <option value="">{t`Not in the file`}</option>
                  {file.names.map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
              </label>
            ))}
            {columns!.time && !file.zone_known && (
              <label>{t`Time zone of the file`}
                <select aria-label={t`Time zone`} value={zone} onChange={(e) => setZone(e.target.value)}>
                  <option value="">{t`Choose…`}</option>
                  {ZONES.map((z) => <option key={z} value={z}>{z === 0 ? 'UTC' : t`UTC ${z > 0 ? '+' : '−'}${Math.abs(z)}`}</option>)}
                </select>
              </label>
            )}
            {file.order_unsure && (
              <label>{t`Order in the dates`}
                <select aria-label={t`Order in the dates`} value={dayFirst ? 'day' : 'month'} onChange={(e) => { setDayFirst(e.target.value === 'day'); void look(columns!, e.target.value === 'day'); }}>
                  <option value="day">{t`Day, month, year`}</option><option value="month">{t`Month, day, year`}</option>
                </select>
              </label>
            )}
          </div>
          <span className="soft">{Object.keys(file.first).length ? t`First target: ${Object.entries(file.first).map(([k, v]) => `${word(k.toLowerCase())} ${v}`).join(', ')}` : t`No target can be read with these columns.`}</span>
          {!columns!.time && <span className="soft">{t`Without times, the targets are shown on the map but not compared with the images.`}</span>}
        </>}
        <div className="row"><button className="main" disabled={busy || !!missing} onClick={add}>{busy ? t`Reading the file…` : missing || t`Add`}</button><button disabled={busy} onClick={close}>{t`Cancel`}</button></div>
      </div>
    </dialog>
  );
}
