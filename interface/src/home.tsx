import { useMemo } from 'react';
import { Bar, imageName, JobButtons, note } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { APP, many, STATE } from './text';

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

  const found = app.images.filter((image) => image.state === 'needs_review' || image.state === 'reviewed').length;
  const steps = [
    { name: 'Load', about: 'Add images: choose files or drop them in the window', go: app.add },
    { name: 'Find', about: fresh ? `Find ships in ${many(fresh, 'new image')}` : 'No new images', go: () => app.go('map'), off: !app.images.length },
    { name: 'Analyze', about: left ? `Review ${many(left, 'ship')} in ${many(app.images.filter((i) => i.to_review).length, 'image')}` : 'Nothing to review', go: () => app.go('gallery'), off: !left },
    { name: 'Insight', about: 'Traffic, lanes and routines, and answers to your questions', go: () => app.go('insights'), off: !found },
    { name: 'Report', about: 'Write it from the insights', go: () => app.go('insights'), off: !found },
  ];
  /** Where the work goes on: what was found comes before what is new. */
  const due = left ? 'Analyze' : fresh ? 'Find' : found ? 'Insight' : 'Load';

  return (
    <div className="home">
      <div className="brand"><img src="/logo.png" alt="" /><div>{APP}{app.status && <small>Version {app.status.version}</small>}</div></div>
      <header>
        <h1>The VISINT working cycle</h1>
        <div className="round">
          <ol className="cycle">
            {steps.map((step) => (
              <li key={step.name} aria-current={step.name === due ? 'step' : undefined}>
                <button disabled={step.off} onClick={step.go}><b>{step.name}</b><span>{step.about}</span></button>
              </li>
            ))}
          </ol>
          <p className="again">and again with the next images</p>
        </div>
      </header>
      <section className="work">
        <h2>Recent work</h2>
        <Pages items={work} height={3.7} empty="No work yet. Add an image to begin.">
          {(image) => {
            const job = app.jobOf(image.id);
            return (
              <div className="item" data-state={image.state} key={image.id}>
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
