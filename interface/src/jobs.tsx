// The same job buttons and words everywhere (UI-4).
import { api, type Image, type Job } from './api';
import { useApp } from './state';
import { duration, many, SATELLITE, STATE, time } from './text';

export function JobButtons({ image }: { image: Image }) {
  const app = useApp();
  const job = app.jobOf(image.id);
  const state = job?.state;
  const change = (action: 'pause' | 'resume' | 'stop' | 'retry') => app.attempt(() => api.changeJob(job!.id, action));
  const start = () => {
    if (state === 'paused') return change('resume');
    if (state === 'failed' || state === 'stopped') return change('retry');
    return app.attempt(() => api.startJobs([image.id], null, app.earlier));
  };
  const remove = () =>
    app.confirm({
      title: 'Delete this work?',
      about: job?.state === 'done'
        ? `This removes the job, ${many(image.ships + image.removed, 'detection')} with your review, and the shapefile. The image itself stays.`
        : 'This removes the job and what it found so far. The image itself stays.',
      yes: 'Delete',
      step: () => api.deleteJob(job!.id),
    });
  const ended = state === 'failed' || state === 'stopped';
  return (
    <>
      <button disabled={!(state === undefined || state === 'paused' || ended)} onClick={start}>
        {state === 'paused' ? 'Resume' : ended ? 'Try again' : 'Start'}
      </button>
      <button disabled={state !== 'running' && state !== 'queued'} onClick={() => change('pause')}>Pause</button>
      <button disabled={state !== 'running' && state !== 'queued' && state !== 'paused'} onClick={() => change('stop')}>Stop</button>
      <button className="bad" disabled={!job} onClick={remove}>Delete</button>
    </>
  );
}

export const imageName = (image: Image) => `${SATELLITE[image.satellite]}, ${time(image.time_utc)} UTC`;

/** One line on where the work stands. */
export function note(image: Image, job: Job | undefined): string {
  const percent = `${Math.floor((job?.progress ?? 0) * 100)}%`;
  switch (image.state) {
    case 'running': {
      if (!job || job.stage !== 'Finding ships') return `${job?.stage ?? 'Starting'}…`;
      const left = job.seconds_left ? `, about ${duration(job.seconds_left)} left` : '';
      return `Finding ships, ${percent}${left}. ${many(job.ships_so_far, 'ship')} so far`;
    }
    case 'paused': return `Paused at ${percent}. Nothing is lost`;
    case 'queued': return 'Waiting for its turn';
    case 'stopped': return `Stopped at ${percent}. ${many(image.ships, 'ship')} found, marked incomplete`;
    case 'failed': return job?.error ?? 'Failed';
    case 'needs_review': return `${many(image.to_review, 'ship')} to review`;
    case 'reviewed': return image.ships ? `${many(image.ships, 'ship')}, all reviewed` : 'No ships found';
    case 'new': return 'Not searched for ships yet';
  }
}

export function Bar({ job }: { job: Job | undefined }) {
  if (!job || !['running', 'paused', 'stopped'].includes(job.state)) return null;
  return <div className="bar"><i style={{ width: `${job.progress * 100}%` }} /></div>;
}

export const stateText = (image: Image, job: Job | undefined) => {
  const { sign, name } = STATE[image.state];
  const percent = job && ['running', 'paused'].includes(job.state) ? ` ${Math.floor(job.progress * 100)}%` : '';
  return `${sign} ${name}${percent}`;
};
