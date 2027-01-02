// The same job buttons and words everywhere (UI-4).
import { api, jobRequest, type Image, type Job } from './api';
import { useApp } from './state';
import { duration, SATELLITE, STATE, time } from './text';
import { many, t, word } from './language';

export function JobButtons({ image }: { image: Image }) {
  const app = useApp();
  const job = app.jobOf(image.id);
  const state = job?.state;
  const change = (action: 'pause' | 'resume' | 'stop' | 'retry') => app.attempt(() => api.changeJob(job!.id, action));
  const start = () => {
    if (state === 'paused') return change('resume');
    if (state === 'failed' || state === 'stopped') return change('retry');
    return app.attempt(() => api.startJobs(jobRequest([image.id], null, app.earlier)));
  };
  const active = state === 'running' || state === 'queued' || state === 'paused';
  const remove = () =>
    app.confirm({
      title: t`Delete this run?`,
      about: (job?.state === 'done'
        ? t`This removes the run, ${many(image.targets + image.removed, 'detection')} with your review, and the shapefile.`
        : t`This removes the run and what it found so far.`) + (active ? ` ${t`The image itself stays.`}` : ''),
      yes: t`Delete`,
      also: active ? undefined : t`Also remove the image from the library. Your original file stays`,
      step: ({ also }) => (also ? api.removeImage(image.id) : api.deleteJob(job!.id)),
    });
  const ended = state === 'failed' || state === 'stopped';
  return (
    <>
      <button disabled={!(state === undefined || state === 'paused' || ended)} onClick={start}>
        {state === 'paused' ? t`Resume` : ended ? t`Try again` : t`Start`}
      </button>
      <button disabled={state !== 'running' && state !== 'queued'} onClick={() => change('pause')}>{t`Pause`}</button>
      <button disabled={!active} onClick={() => change('stop')}>{t`Stop`}</button>
      <button className="bad" disabled={!job} onClick={remove}>{t`Delete`}</button>
    </>
  );
}

export const imageName = (image: Image) => `${SATELLITE[image.satellite]}, ${time(image.time_utc)} UTC`;

/** One line on where the work stands. */
export function note(image: Image, job: Job | undefined): string {
  const percent = `${Math.floor((job?.progress ?? 0) * 100)}%`;
  switch (image.state) {
    case 'running': {
      const measured = job?.stage?.match(/^Measuring targets, (\d+) of (\d+)$/);
      if (measured) return t`Measuring targets, ${measured[1]!} of ${measured[2]!}`;
      if (!job || job.stage !== 'Finding targets') return `${word(job?.stage ?? 'Starting')}…`;
      const left = job.seconds_left ? t`, about ${duration(job.seconds_left)} left` : '';
      return t`Finding targets, ${percent}${left}. ${many(job.targets_so_far, 'target')} so far`;
    }
    case 'paused': return t`Paused at ${percent}. Nothing is lost`;
    case 'queued': return t`Waiting for its turn`;
    case 'stopped': return t`Stopped at ${percent}. ${many(image.targets, 'target')} found, marked incomplete`;
    case 'failed': return job?.error ?? t`Failed`;
    case 'needs_review': return t`${many(image.to_review, 'target')} to review`;
    case 'reviewed': return image.targets ? t`${many(image.targets, 'target')}, all reviewed` : t`No targets found`;
    case 'new': return t`Not searched for targets yet`;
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
