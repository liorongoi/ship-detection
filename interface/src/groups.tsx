// What the operator calls a job: images whose runs belong together. In the code it is a group,
// because a job there is one run on one image.
import { useState } from 'react';
import { api, type Group, type GroupChoice, type Image } from './api';
import { useApp, type App } from './state';
import { many, t } from './language';

/** A line of a list: the head of a group, or an image under it. */
export type Line = { head: Group | null; images: Image[] } | { image: Image; inside: boolean };

/** The images group by group, in the order of `groups`. Without any group it is a plain list. */
export function lines(images: Image[], groups: (Group | null)[], folded: Set<string>): Line[] {
  if (!groups.some((g) => g)) return images.map((image) => ({ image, inside: false }));
  return groups.flatMap((head): Line[] => {
    const its = images.filter((i) => i.group_id === (head?.id ?? null));
    if (!head && !its.length) return [];
    return [{ head, images: its }, ...(folded.has(head?.id ?? '') ? [] : its.map((image) => ({ image, inside: true })))];
  });
}

/** The first line of a job. Pressing its name folds its images away. `children` comes before the name. */
export function GroupHead({ head, images: listed, children }: { head: Group | null; images: Image[]; children?: React.ReactNode }) {
  const app = useApp();
  // Home leaves out images without a run, but they belong to the job and go with it.
  const images = head ? app.images.filter((i) => i.group_id === head.id) : listed;
  const id = head?.id ?? '';
  const away = app.folded.has(id);
  const waiting = images.reduce((sum, i) => sum + i.to_review, 0);
  const about = `${many(images.length, 'image')}${waiting ? `, ${t`${waiting} to review`}` : ''}`;
  return (
    <div className="item group">
      {children ?? <span />}
      <button className="name" aria-expanded={!away} title={head?.name} onClick={() => app.fold(id, !away)}>
        <div className="cut"><i aria-hidden="true" />{head?.name ?? t`Not in a job`}</div>
        <span className="soft cut">{about}</span>
      </button>
      {head && <div className="row"><JobTools job={head} images={images} /></div>}
    </div>
  );
}

/** Renames or deletes a job. */
export function JobTools({ job: head, images }: { job: Group; images: Image[] }) {
  const app = useApp();
  return (
    <>
      <button className="icon" aria-label={t`Rename ${head.name}`} title={t`Rename the job`} onClick={() => rename(app, head)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1-5L16 4l4 4L9 19zM13 7l4 4" /></svg></button>
      <button className="icon bad" aria-label={t`Delete ${head.name}`} title={t`Delete the job`} onClick={() => remove(app, head, images)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5" /></svg></button>
    </>
  );
}

export const rename = (app: App, group: Group) => app.confirm({
  title: t`Rename the job`, about: t`Its images and targets stay as they are.`, yes: t`Save`, name: group.name,
  step: ({ name }) => api.renameGroup(group.id, name),
});

export function remove(app: App, group: Group, images: Image[]) {
  const found = images.reduce((sum, i) => sum + i.targets + i.removed, 0);
  const along = ['nothing', 'runs', 'images'] as const;
  app.confirm({
    title: t`Delete the job ${group.name}?`,
    about: (app.workflows.some((w) => w.id === group.id) ? t`Its workflow is deleted too. ` : '') + (images.length ? t`It holds ${many(images.length, 'image')} with ${many(found, 'detection')}. Your original image files always stay.` : t`It holds no images.`),
    yes: t`Delete`,
    choices: images.length ? [t`Only the job. Its images and targets stay in the library`, t`The job and its runs, with their targets, your review and the shapefiles. The images stay`, t`Everything: the job, its runs, and its images in the library`] : undefined,
    step: ({ choice }) => api.deleteGroup(group.id, along[choice]!),
  });
}

const NEW = 'new', NONE = 'none', KEEP = 'keep';

/** Asks for the name of a new job and puts these images in it. */
const begin = (app: App, ids: string[]) => app.confirm({
  title: t`New job`, about: t`A job holds the runs that belong together, such as one port or one week.`, yes: t`Make the job`, name: '',
  step: ({ name }) => api.moveImages(ids, { name }),
});

/** The job of one image, on its card. */
export function GroupOf({ image }: { image: Image }) {
  const app = useApp();
  const choose = (value: string) => {
    if (value === NEW) begin(app, [image.id]);
    else void app.attempt(() => api.moveImages([image.id], value === NONE ? {} : { id: value }));
  };
  return (
    <label className="soft">{t`Job`}
      <select aria-label={t`Job`} value={image.group_id ?? NONE} onChange={(e) => choose(e.target.value)}>
        <option value={NONE}>{t`No job`}</option>
        {app.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        <option value={NEW}>{t`New job…`}</option>
      </select>
    </label>
  );
}

/** Which job the ticked images go to, with a run or without one. */
export function useGroupChoice() {
  const app = useApp();
  const [picked, pick] = useState('');
  const [name, setName] = useState('');
  const ids = [...app.ticked];
  const grouped = app.images.some((i) => i.group_id && app.ticked.has(i.id));
  const known = picked === NEW || (picked === KEEP && grouped) || picked === NONE || app.groups.some((g) => g.id === picked);
  const value = known ? picked : grouped ? KEEP : NONE;
  const choice: GroupChoice | null = value === KEEP || (value === NONE && !grouped) ? null : value === NEW ? { name } : value === NONE ? {} : { id: value };
  const clear = () => { pick(''); setName(''); };
  const move = async () => {
    if (choice && await app.attempt(() => api.moveImages(ids, choice))) { app.tick(ids, false); clear(); }
  };
  const unnamed = value === NEW && !name.trim();
  const field = (
    <>
      <div className="row into">
        <label>{t`Job`}
          <select aria-label={t`Job for the ticked images`} value={value} onChange={(e) => pick(e.target.value)}>
            {grouped && <option value={KEEP}>{t`Stay in their job`}</option>}
            <option value={NONE}>{t`No job`}</option>
            {app.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
            <option value={NEW}>{t`New job…`}</option>
          </select>
        </label>
        <button title={t`Moves the ticked images without a new run`} disabled={!choice || unnamed} onClick={move}>{t`Only move`}</button>
      </div>
      {value === NEW && <input autoFocus className="into" aria-label={t`Name of the job`} placeholder={t`Name of the job`} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />}
    </>
  );
  return { choice, unnamed, clear, field };
}
