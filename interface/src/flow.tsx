// The modes of a workflow, and its steps in one line.
import type { WorkflowPlan } from './api';
import { Icon } from './icon';
import { useApp } from './state';
import { t } from './language';

export type Mode = WorkflowPlan['mode'];
export const MODE: Record<Mode, { name: string; about: string; icon: string }> = {
  folder: { name: t`Watch a folder`, about: t`Every new image in the folder is searched`, icon: 'M3 6h6l2 2h10v11H3zM12 11v5M9.5 13.5h5' },
  monitor: { name: t`Watch an archive`, about: t`New images of your area, from now on`, icon: 'M12 3a9 9 0 1 0 9 9M12 8a4 4 0 1 0 4 4M12 12l7-7' },
  history: { name: t`Search the past`, about: t`Images an archive already has, once`, icon: 'M4 5v5h5M4.5 10a8 8 0 1 1-.5 4M12 8v4l3 2' },
  hybrid: { name: t`Past and future`, about: t`First the past, then every new image`, icon: 'M4 6v4h4M4.5 10a8 8 0 0 1 14-3M12 8v4l3 2M20 18v-4h-4M19.5 14a8 8 0 0 1-14 3' },
};

/** Where the images of an archive come from. */
export const SOURCE: Record<WorkflowPlan['source'], string> = { online: t`Online archive`, catalog: t`Your catalog`, folder: t`Local archive` };

/** What the workflow does, in one line of steps. */
export function Flow({ plan, now }: { plan: WorkflowPlan; now?: string }) {
  const app = useApp();
  const source = plan.mode === 'folder' ? t`Folder` : SOURCE[plan.source];
  const steps = [
    { id: 'source', name: source, icon: MODE[plan.mode].icon },
    ...(plan.georegister ? [{ id: 'registering', name: t`Geo-registration`, icon: GEO }] : []),
    { id: 'searching', name: app.algorithm?.title ?? t`Find targets`, icon: 'M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12M14.5 14.500L20 20' },
    { id: 'notify', name: plan.notify === 'alert' ? t`Alert` : t`Results open`, icon: plan.notify === 'alert' ? BELL : SCREEN },
  ];
  return <ol className="flow" aria-label={t`Steps of the workflow`}>{steps.map((step) => <li key={step.id} aria-current={step.id === now ? 'step' : undefined}><Icon path={step.icon} /><span className="cut">{step.name}</span></li>)}</ol>;
}
export const GEO = 'M12 21s7-6.2 7-11a7 7 0 0 0-14 0c0 4.8 7 11 7 11M12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5';
export const BELL = 'M6 17V11a6 6 0 0 1 12 0v6l2 2H4zM10 21h4';
export const SCREEN = 'M3 5h18v12H3zM8 21h8M12 17v4';
