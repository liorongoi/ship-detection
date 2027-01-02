import { useMemo } from 'react';
import { Bar, imageName, JobButtons, note } from './jobs';
import { GroupHead, lines } from './groups';
import { Pages } from './pages';
import { useApp } from './state';
import { APP, STATE } from './text';
import { many, t } from './language';

export function Home() {
  const app = useApp();
  const left = app.images.reduce((sum, image) => sum + image.to_review, 0);
  const fresh = app.images.filter((image) => image.state === 'new').length;
  const work = useMemo(() => {
    const order = (state: string) => ['running', 'queued', 'paused', 'failed', 'stopped'].indexOf(state) >>> 0;
    const place = (id: string) => app.jobOf(id)?.position ?? 0;
    return app.images
      .filter((image) => image.state !== 'new')
      .sort((a, b) => order(a.state) - order(b.state) || (a.state === 'queued' ? place(a.id) - place(b.id) : place(b.id) - place(a.id)));
  }, [app.images, app.now.jobs]);

  /** The job with the most urgent work comes first. */
  const listed = useMemo(() => {
    const order = [...new Set(work.map((image) => image.group_id))].map((id) => app.groups.find((g) => g.id === id) ?? null);
    return lines(work, order, app.folded);
  }, [work, app.groups, app.folded]);

  const found = app.images.filter((image) => image.state === 'needs_review' || image.state === 'reviewed').length;
  const steps = [
    { name: t`Load`, about: t`Add images: choose files or drop them in the window`, go: app.add },
    { name: t`Find`, about: fresh ? t`Find targets in ${many(fresh, 'new image')}` : t`No new images`, go: () => app.review('map', null), off: !app.images.length },
    { name: t`Analyze`, about: left ? t`Review ${many(left, 'target')} in ${many(app.images.filter((i) => i.to_review).length, 'image')}` : t`Nothing to review`, go: () => app.review('gallery', null), off: !left },
    { name: t`Insight`, about: app.moves ? t`Traffic, lanes and routines` : t`Where targets gather, and what changes`, go: () => app.go('insights'), off: !found },
    { name: t`Report`, about: t`Write it from the insights`, go: () => app.go('insights'), off: !found },
  ];
  /** Where the work goes on: what was found comes before what is new. */
  const due = left ? t`Analyze` : fresh ? t`Find` : found ? t`Insight` : t`Load`;

  return (
    <div className="home">
      <div className="brand"><img src="/logo.png" alt="" /><div>{APP}{app.status && <small>{t`Version ${app.status.version}`}</small>}</div></div>
      <header>
        <h1>{t`The VISINT working cycle`}</h1>
        <div className="round">
          <ol className="cycle">
            {steps.map((step) => (
              <li key={step.name} aria-current={step.name === due ? 'step' : undefined}>
                <button disabled={step.off} onClick={step.go}><b>{step.name}</b><span>{step.about}</span></button>
              </li>
            ))}
          </ol>
          <p className="again">{t`and again with the next images`}</p>
        </div>
      </header>
      <section className="work">
        <h2>{t`Recent work`}</h2>
        <Pages items={listed} height={3.7} empty={t`No work yet. Add an image to begin.`}>
          {(line) => {
            if ('head' in line) return <GroupHead key={line.head?.id ?? ''} head={line.head} images={line.images} />;
            const { image, inside } = line;
            const job = app.jobOf(image.id);
            return (
              <div className={`item${inside ? ' inside' : ''}`} data-state={image.state} key={image.id}>
                <span aria-hidden="true">{STATE[image.state].sign}</span>
                <button className="name" onClick={() => app.show(image.id)}>
                  <div className="cut">{imageName(image)}</div>
                  <span className="soft cut" title={note(image, job)}>{note(image, job)}</span>
                  <Bar job={job} />
                </button>
                <div className="row wide"><JobButtons image={image} /></div>
              </div>
            );
          }}
        </Pages>
      </section>
    </div>
  );
}
