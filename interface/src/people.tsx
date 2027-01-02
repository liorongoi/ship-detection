// Who may use a shared server. Only its administrators see this.
import { useCallback, useEffect, useState } from 'react';
import { api, type Person, type PersonalLink } from './api';
import { Dialog } from './dialog';
import { Pages } from './pages';
import { useApp } from './state';
import { time } from './text';
import { t } from './language';

export function PeopleDialog({ close }: { close: () => void }) {
  const app = useApp();
  const [people, setPeople] = useState<Person[]>([]);
  const [name, setName] = useState('');
  const [role, setRole] = useState<Person['role']>('member');
  const [link, setLink] = useState<PersonalLink | null>(null);
  const [copied, setCopied] = useState(false);
  const look = useCallback(async () => setPeople(await api.people()), []);
  useEffect(() => { void app.attempt(look); }, [look]);

  const change = (step: () => Promise<PersonalLink | void>) => app.attempt(async () => {
    const made = await step();
    setCopied(false);
    setLink(made ?? null);
    await look();
  });
  const add = (event: React.FormEvent) => {
    event.preventDefault();
    void change(() => api.addPerson(name.trim(), role)).then((good) => { if (good) { setName(''); setRole('member'); } });
  };
  const copy = () => app.attempt(async () => { await navigator.clipboard.writeText(link!.address); setCopied(true); });
  const roles = <><option value="member">{t`Member`}</option><option value="administrator">{t`Administrator`}</option></>;
  return (
    <Dialog close={close}>
      <div className="ask people">
        <h2>{t`People`}</h2>
        <p className="soft">{t`Each person opens the app with a personal link and needs no password. Whoever has a link can use it, so give it only to its person.`}</p>
        <div className="answers sources">
          <Pages items={people} height={3.2} empty="">
            {(one) => (
              <div className="item" key={one.id}>
                <div>
                  <div className="cut" title={one.name}><b>{one.name}</b></div>
                  <div className="soft cut">{one.seen_utc ? t`Last here ${time(one.seen_utc)} UTC` : t`Has not come in yet`}</div>
                </div>
                <div className="row">
                  <select aria-label={t`Role of ${one.name}`} value={one.role} onChange={(e) => change(() => api.changeRole(one.id, e.target.value as Person['role']))}>{roles}</select>
                  <button aria-label={t`New link for ${one.name}`} onClick={() => app.confirm({
                    title: t`Make a new link for ${one.name}?`, about: t`The link before stops working at once, on all computers.`, yes: t`New link`, step: () => change(() => api.newLink(one.id)),
                  })}>{t`New link`}</button>
                  <button className="bad" aria-label={t`Remove ${one.name}`} onClick={() => app.confirm({
                    title: t`Remove ${one.name}?`, about: t`The personal link stops working. What this person decided stays, with the name.`, yes: t`Remove`, step: () => change(() => api.removePerson(one.id)),
                  })}>{t`Remove`}</button>
                </div>
              </div>
            )}
          </Pages>
        </div>
        {link && (
          <div className="link" role="status">
            <b>{t`The link of ${link.name}. It is shown only now.`}</b>
            <div className="row"><input readOnly dir="ltr" aria-label={t`Personal link`} value={link.address} onFocus={(e) => e.target.select()} /><button className="main" onClick={copy}>{copied ? t`Copied` : t`Copy`}</button></div>
          </div>
        )}
        <form className="row wrap" onSubmit={add}>
          <input aria-label={t`Name`} placeholder={t`Name`} maxLength={40} value={name} onChange={(e) => setName(e.target.value)} />
          <select aria-label={t`Role`} value={role} onChange={(e) => setRole(e.target.value as Person['role'])}>{roles}</select>
          <button className="main" disabled={!name.trim()}>{t`Add`}</button>
          <span className="push" /><button type="button" onClick={close}>{t`Close`}</button>
        </form>
      </div>
    </Dialog>
  );
}
