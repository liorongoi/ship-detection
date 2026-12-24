import { useMemo } from 'react';
import { Bar, imageName, JobButtons, note } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { many, STATE } from './text';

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
  const review = app.images.find((image) => image.to_review > 0);

  return (
    <div className="home">
      <header>
        <h1>Find ships in satellite images</h1>
        <p>Add an image. The app recognises the satellite and does the rest.</p>
        <div className="start">
          <button onClick={app.add}>Add images<span>Choose files or drop them in the window</span></button>
          <button onClick={() => app.go('map')}>
            {fresh ? `Find ships in ${many(fresh, 'new image')}` : 'Open the map'}
            <span>{fresh ? 'Tick them on the map screen' : many(app.images.length, 'image') + ' in the library'}</span>
          </button>
          <button disabled={!review} onClick={() => review && app.show(review.id)}>
            {left ? `Review ${many(left, 'ship')}` : 'Nothing to review'}
            <span>{left ? `In ${many(app.images.filter((i) => i.to_review).length, 'image')}` : 'Found ships wait here for your decision'}</span>
          </button>
        </div>
      </header>
      <section className="work">
        <h2>Recent work</h2>
        <Pages items={work} height={3.7} empty="No work yet. Add an image to begin.">
          {(image) => {
            const job = app.jobOf(image.id);
            return (
              <div className="item" key={image.id}>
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
