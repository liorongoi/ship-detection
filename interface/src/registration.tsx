// Geo-registration: an image is compared with a map, and moved to its right place (GEO-1 to GEO-5).
import { useEffect, useState } from 'react';
import { api, type Image, type RegistrationOptions, type Source } from './api';
import { Dialog } from './dialog';
import { imageName } from './jobs';
import { useApp, useKept, type App } from './state';
import { t } from './language';

const ERRORS = [10, 20, 30, 50];
const TOWARDS = [t`north`, t`north-east`, t`east`, t`south-east`, t`south`, t`south-west`, t`west`, t`north-west`];
const of = (sources: Source[], purpose: Source['purpose']) => sources.filter((s) => s.purpose === purpose);

/** What was chosen the last time, as far as it can still be used. */
function useOptions(): [RegistrationOptions | null, (options: RegistrationOptions) => void] {
  const { sources } = useApp();
  const [kept, keep] = useKept<string>('registration', '{}');
  return [usual(sources, JSON.parse(kept)), (options) => keep(JSON.stringify(options))];
}

/** Options that work with these sources, or null if there is no map to compare with. */
export function usual(sources: Source[], wanted: Partial<RegistrationOptions> = {}): RegistrationOptions | null {
  const usable = (purpose: Source['purpose'], id: string | null | undefined) => {
    const ready = of(sources, purpose).filter((s) => !s.problem);
    // An orthophoto shows one place only, so a service is the better guess.
    return (ready.find((s) => s.id === id) ?? ready.find((s) => s.kind !== 'file') ?? ready[0])?.id;
  };
  const reference = usable('map', wanted.reference);
  if (!reference) return null;
  return { reference, heights: wanted.heights === null ? null : usable('heights', wanted.heights) ?? null, target_m: wanted.target_m ?? 30 };
}

/** The choices of the step: with which map, with which heights, and how exactly. */
export function RegistrationChoice({ value, onChange }: { value: RegistrationOptions; onChange: (value: RegistrationOptions) => void }) {
  const { sources } = useApp();
  const gone = (id?: string | null) => !!id && !sources.some((s) => s.id === id) && <option value={id} disabled>{t`Removed. Choose another`}</option>;
  const list = (purpose: Source['purpose']) => of(sources, purpose).map((s) => <option key={s.id} value={s.id} disabled={!!s.problem}>{s.name}{s.problem ? ` (${t`not now`})` : ''}</option>);
  return (
    <div className="columns">
      <label title={t`The map service or orthophoto that shows the right place`}>{t`Compare with`}
        <select aria-label={t`Compare with`} value={value.reference} onChange={(e) => onChange({ ...value, reference: e.target.value })}>{gone(value.reference)}{list('map')}</select>
      </label>
      <label title={t`Mountains are displaced in radar images. The heights correct that`}>{t`Heights (DTM)`}
        <select aria-label={t`Heights (DTM)`} value={value.heights ?? ''} onChange={(e) => onChange({ ...value, heights: e.target.value || null })}>
          <option value="">{t`Without heights`}</option>{gone(value.heights)}{list('heights')}
        </select>
      </label>
      <label title={t`If the error stays larger at the check places, the image is not moved`}>{t`Accepted error`}
        <select aria-label={t`Accepted error`} value={value.target_m} onChange={(e) => onChange({ ...value, target_m: Number(e.target.value) })}>
          {[...new Set([...ERRORS, value.target_m!])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{t`up to ${m} m`}</option>)}
        </select>
      </label>
    </div>
  );
}

const NO_MAP = t`There is no map to compare with yet. Add one under Maps and heights in Settings, or allow the internet there.`;

/** Asks how, and then does it. Without `ids` it only keeps the choices. */
function RegistrationDialog({ ids, about, chosen: [options, setOptions], close }: { ids?: string[]; about: string; chosen: ReturnType<typeof useOptions>; close: () => void }) {
  const app = useApp();
  const start = async () => {
    if (await app.attempt(() => api.register({ image_ids: ids!, options: options!, run: null }))) close();
  };
  return (
    <Dialog close={close}>
      <div className="ask">
        <h2>{t`Geo-registration`}</h2>
        <p className="soft">{about}</p>
        {options ? <RegistrationChoice value={options} onChange={setOptions} /> : <p>{NO_MAP}</p>}
        <div className="row">
          {options ? ids ? <button className="main" onClick={start}>{t`Geo-register`}</button> : <button className="main" onClick={close}>{t`Done`}</button>
            : <button className="main" onClick={() => { close(); app.go('settings'); }}>{t`Open Settings`}</button>}
          {(ids || !options) && <button onClick={close}>{t`Cancel`}</button>}
        </div>
      </div>
    </Dialog>
  );
}

/** The optional step before a search. `start` begins both, and is null while it is switched off. */
export function useRegistrationFirst() {
  const { sources } = useApp();
  const [on, setOn] = useKept<'on' | 'off'>('register', 'off');
  const chosen = useOptions();
  const [options] = chosen;
  const [open, setOpen] = useState(false);
  const name = sources.find((s) => s.id === options?.reference)?.name;
  const field = (
    <>
      <div className="row first">
        <label title={t`Puts each image in its right place on the map before targets are searched`}>
          <input type="checkbox" checked={on === 'on' && !!options} onChange={(e) => { setOn(e.target.checked ? 'on' : 'off'); if (!options) setOpen(true); }} />{t`Geo-register first`}
        </label>
        {on === 'on' && options && <button className="plain cut" title={t`Change the map, the heights or the accepted error`} onClick={() => setOpen(true)}>{t`${name!}, ${options.target_m!} m`}</button>}
      </div>
      {open && <RegistrationDialog chosen={chosen} about={t`Before targets are searched, each image is compared with this map and moved to its right place. Your files are never changed.`} close={() => setOpen(false)} />}
    </>
  );
  return { options: on === 'on' ? options : null, field };
}

/** One line on where the image lies. */
function place(image: Image, app: App): string {
  const r = image.registration;
  if (!r) return t`As its files say`;
  if (r.state === 'waiting') return t`Geo-registration waits for its turn`;
  if (r.state === 'running') return `${app.now.registering ?? t`Starting`}…`;
  if (r.state === 'failed') return r.applied ? t`The earlier correction stays` : t`Not corrected`;
  return r.moved_m! < 1 ? t`Right. Error ${Math.round(r.check_m!)} m` : t`Moved ${Math.round(r.moved_m!)} m. Error ${Math.round(r.check_m!)} m`;
}

/** The position of an image, on its card. */
export function Position({ image, busy }: { image: Image; busy: boolean }) {
  const app = useApp();
  const [open, setOpen] = useState<'ask' | 'result' | null>(null);
  const chosen = useOptions();
  const r = image.registration;
  const active = r?.state === 'waiting' || r?.state === 'running';
  return (
    <div className="position">
      <div><span className="soft">{t`Position`}</span><div className="cut" title={r?.note ?? undefined}><b>{place(image, app)}</b></div></div>
      {active ? <button onClick={() => app.attempt(() => api.stopRegistration(image.id))}>{t`Stop`}</button>
        : r ? <button onClick={() => setOpen('result')}>{t`Result`}</button>
          : <button disabled={busy} onClick={() => setOpen('ask')}>{t`Geo-register`}</button>}
      {open === 'ask' && <RegistrationDialog ids={[image.id]} chosen={chosen} about={t`${imageName(image)} is compared with this map and moved to its right place. Its targets move with it. Your files are never changed.`} close={() => setOpen(null)} />}
      {open === 'result' && r && <Result image={image} busy={busy} again={() => setOpen('ask')} close={() => setOpen(null)} />}
    </div>
  );
}

/** What it came to: the numbers, and places where the map and the image take turns, before and after. */
function Result({ image, busy, again, close }: { image: Image; busy: boolean; again: () => void; close: () => void }) {
  const app = useApp();
  const r = image.registration!;
  const [when, setWhen] = useState<'before' | 'after'>('after');
  const [number, setNumber] = useState(0);
  const [picture, setPicture] = useState('');
  useEffect(() => {
    if (!r.pictures) return;
    setPicture(''); // or the old one would stand under the new name
    const end = new AbortController();
    let address = '';
    api.registrationPicture(image.id, number, when, end.signal).then((a) => { address = a; setPicture(a); }, () => undefined);
    return () => { end.abort(); if (address) URL.revokeObjectURL(address); };
  }, [image.id, number, when, r.pictures]);
  const done = r.state === 'done';
  const undo = async () => { if (await app.attempt(() => api.undoRegistration(image.id))) { app.say(t`The image lies where its files say again, and its targets with it.`); close(); } };
  return (
    <Dialog close={close} look={r.pictures > 0 && 'alone'}>
      <div className={r.pictures ? 'result' : 'ask'}>
        <div>
          <h2>{done ? r.moved_m! < 1 ? t`The image lies right` : t`Moved ${Math.round(r.moved_m!)} m to the ${TOWARDS[Math.round(r.bearing_deg! / 45) % 8]!}` : r.applied ? t`The earlier correction stays` : t`The position was not corrected`}</h2>
          <span className="soft">{imageName(image)}</span>
        </div>
        {r.note && <p role={done ? undefined : 'alert'}>{r.note}</p>}
        {r.pictures > 0 && (
          <div className="compare">
            <img src={picture || undefined} alt={when === 'after' ? t`The map and the image in turn, after` : t`The map and the image in turn, before`} />
            <div className="facts">
              <div className="row pair" role="group" aria-label={t`Before or after`}>
                <button aria-pressed={when === 'before'} onClick={() => setWhen('before')}>{t`Before`}</button>
                <button aria-pressed={when === 'after'} onClick={() => setWhen('after')}>{t`After`}</button>
              </div>
              <span className="soft">{t`The squares show the map and the image in turn. Coasts and roads run on without a break where both agree.`}</span>
              <dl>
                <dt>{t`Error before`}</dt><dd>{t`${Math.round(r.before_m!)} m`}</dd>
                {(done || !r.applied) && <><dt>{t`Error now`}</dt><dd>{t`${Math.round(done ? r.check_m! : r.before_m!)} m`}</dd></>}
                <dt>{t`Accepted error`}</dt><dd>{t`${r.target_m} m`}</dd>
                <dt>{t`Check places`}</dt><dd>{r.places}</dd>
                <dt>{t`Map`}</dt><dd>{r.reference}</dd>
                <dt>{t`Heights`}</dt><dd>{r.heights ?? t`not used`}</dd>
              </dl>
              <span className="soft">{t`At 90 percent of the check places, which did not take part in the correction, the error is no larger than this.`}</span>
              <div className="row">
                <button disabled={!number} onClick={() => setNumber(number - 1)}>{t`‹ Back`}</button>
                <span>{t`Place ${number + 1} of ${r.pictures}`}</span>
                <button disabled={number + 1 >= r.pictures} onClick={() => setNumber(number + 1)}>{t`Next ›`}</button>
              </div>
            </div>
          </div>
        )}
        <div className="row">
          {r.applied && <button className="bad" disabled={busy} onClick={undo}>{t`Put it back`}</button>}
          <button disabled={busy} onClick={again}>{t`Geo-register again`}</button>
          <span className="push" /><button className="main" onClick={close}>{t`Close`}</button>
        </div>
      </div>
    </Dialog>
  );
}

