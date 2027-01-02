// Calls to the local service. The types come from its published description.
import { t } from './language';
import type { components } from './schema';

type Schemas = components['schemas'];
export type Image = Schemas['Image'];
/** One run on one image. What the screens call a job is a `Group`. */
export type Job = Schemas['Job'];
export type Group = Schemas['Group'];
export type GroupChoice = Schemas['GroupChoice'];
export type Workflow = Schemas['Workflow'];
export type WorkflowPlan = Schemas['WorkflowPlan'];
export type WorkflowItem = Schemas['WorkflowItem'];
export type CatalogFolder = Schemas['CatalogFolder'];
export type CatalogEntry = Schemas['CatalogEntry'];
export type CatalogSearch = Schemas['CatalogSearch'];
export type Now = Schemas['Now'];
export type Orthophoto = Schemas['Orthophoto'];
export type Target = Schemas['Target'];
export type Status = Schemas['Status'];
export type ImportResult = Schemas['ImportResult'];
export type JobAction = Schemas['JobAction'];
export type FoundImage = Schemas['FoundImage'];
export type SearchRequest = Schemas['SearchRequest'];
export type AisColumns = Schemas['AisColumns'];
export type AisFile = Schemas['AisFile'];
export type AisLayer = Schemas['AisLayer'];
export type Insights = Schemas['Insights'];
export type AreaImages = Schemas['AreaImages'];
export type Line = Schemas['Line'];
export type ChatStep = Schemas['ChatStep'];
export type ChatAnswer = Schemas['ChatAnswer'];
export type ChatTable = Schemas['ChatTable'];
export type Algorithm = Schemas['Algorithm'];
export type Algorithms = Schemas['Algorithms'];
export type Source = Schemas['Source'];
export type SourceOffer = Schemas['SourceOffer'];
export type SourceCheck = Schemas['SourceCheck'];
export type RegistrationOptions = Schemas['RegistrationOptions'];
export type Person = Schemas['Person'];
export type PersonalLink = Schemas['PersonalLink'];
export type ServerFolder = Schemas['ServerFolder'];
export type ServerEntry = Schemas['ServerEntry'];
export type OwnDetector = Schemas['OwnDetector'];
export type OwnTraining = Schemas['OwnTraining'];
/** Longitudes and latitudes of the corners, without the first one again. */
export type Ring = [number, number][];
export type Polygon = { type: 'Polygon'; coordinates: [number, number][][] };

/** A refusal or failure, in words the operator can use. */
export class Problem extends Error {}

/** Whether several people share a server, and its files are not those of this computer. */
export const shared = document.documentElement.dataset.shared !== undefined;

/** The icon, or the personal link, opens this page with the secret after a #. It is never in a cookie.
 * It stays in this tab. A server is opened again without the link, so there the browser keeps it. */
function readKey(): string {
  const place = shared ? localStorage : sessionStorage;
  const given = new URLSearchParams(location.hash.slice(1)).get('key');
  const saved = place.getItem('key');
  // Another page could open this one with a link of its own, and so take the saved one away.
  const keep = shared && given && saved && given !== saved && !confirm(t`Open the app with the new personal link? The one saved in this browser is replaced.`);
  if (given) history.replaceState(null, '', location.pathname);
  if (given && !keep) {
    place.setItem('key', given);
  }
  return place.getItem('key') ?? '';
}
// A new personal link differs only after the #, and then the browser does not load the page again.
if (shared) addEventListener('hashchange', () => { if (location.hash.startsWith('#key=')) location.reload(); });
export const SIGNED = { 'x-visint-session': readKey() };

export const signedIn = SIGNED['x-visint-session'] !== '';

export const LOST = shared ? t`The server does not answer, or your personal link no longer works. Ask your administrator.` : t`The app does not answer. Open it again from its icon.`;

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const isFile = body instanceof Blob;
  const ask = () => fetch(`/api/${path}`, {
    method, signal,
    headers: body === undefined || isFile ? SIGNED : { ...SIGNED, 'content-type': 'application/json' },
    body: body === undefined ? undefined : isFile ? body : JSON.stringify(body),
  });
  // A connection can fail for a moment. What only reads is asked again, or a list would stay empty.
  const reads = method === 'GET' || path === 'catalog/search';
  let answer: Response | undefined;
  for (let left = reads ? 2 : 0; !answer; left -= 1) {
    try {
      answer = await ask();
    } catch {
      if (!left || signal?.aborted) throw new Problem(LOST);
      await new Promise((again) => setTimeout(again, 300));
    }
  }
  if (!answer.ok) {
    const content = await answer.json().catch(() => null);
    throw new Problem(typeof content?.message === 'string' ? `${content.message}${content.details ? ` (${content.details})` : ''}` : t`This did not work. Try again.`);
  }
  return answer.status === 204 ? (undefined as T) : answer.json();
}

export const jobRequest = (image_ids: string[], area: Polygon | null, earlier: Record<string, string>, group: GroupChoice | null = null): Schemas['JobRequest'] =>
  ({ image_ids, area, earlier_image_ids: Object.fromEntries(Object.entries(earlier).filter(([id]) => image_ids.includes(id))), group });

export type Kind = 'files' | 'folder' | 'heights' | 'orthophoto' | 'backup' | 'new_backup' | 'area' | 'ais' | 'new_log' | 'new_pdf';
/** Set by the dialog that stands in for the window of the system. */
export const picker: { open: ((kind: Kind) => Promise<string[]>) | null } = { open: null };

export const CHOOSING = shared ? t`Choosing…` : t`Choose in the window that opened. It may be behind this one.`;

const saveAs = async (kind: Schemas['SaveAs']['kind']) => [await call<string>('POST', 'save-as', { kind })];
const isNew = (kind: Kind): kind is 'new_backup' | 'new_log' | 'new_pdf' => kind.startsWith('new_');

/** Has the browser save a file of the server, or open a report in a tab. */
async function fetchFile(what: Partial<Schemas['Fetch']>, tab?: Window | null) {
  try {
    const address = await call<string>('POST', 'fetch', what);
    if (tab) tab.location.href = address;
    else Object.assign(document.createElement('a'), { href: address, download: '' }).click();
  } catch (error) {
    tab?.close();
    throw error;
  }
}

const name = (path: string) => path.split('/').map(encodeURIComponent).join('/');

export const api = {
  status: () => call<Status>('GET', 'status'),
  images: () => call<Image[]>('GET', 'images'),
  addImages: (paths: string[], copy: boolean) =>
    call<ImportResult[]>('POST', 'images', { paths, copy_to_library: copy }),
  removeImage: (id: string) => call<void>('DELETE', `images/${id}`),
  choose: (kind: Kind): Promise<string[]> => !shared ? call('POST', 'choose', { kind }) : isNew(kind) ? saveAs(kind) : picker.open!(kind),
  /** A folder for the training data. */
  chooseForTraining: (): Promise<string[]> => (shared ? saveAs('new_training') : call('POST', 'choose', { kind: 'folder' })),
  fetchFile,
  people: () => call<Person[]>('GET', 'people'),
  addPerson: (name: string, role: Person['role']) => call<PersonalLink>('POST', 'people', { name, role }),
  newLink: (id: string) => call<PersonalLink>('POST', `people/${id}/link`),
  changeRole: (id: string, role: Person['role']) => call<void>('PUT', `people/${id}/role`, { role }),
  removePerson: (id: string) => call<void>('DELETE', `people/${id}`),
  serverFiles: (path: string | null) => call<ServerFolder>('GET', `server-files${path === null ? '' : `?path=${encodeURIComponent(path)}`}`),
  upload: (file: File) => call<string>('PUT', `uploads/${encodeURIComponent(file.name)}`, file),
  orthophotos: () => call<Orthophoto[]>('GET', 'orthophotos'),
  addOrthophoto: (path: string) => call<void>('POST', 'orthophotos', { path }),
  removeOrthophoto: (id: string) => call<void>('DELETE', `orthophotos/${id}`),
  sources: () => call<Source[]>('GET', 'sources'),
  lookAtSource: (request: Schemas['SourceLook']) => call<SourceOffer>('POST', 'sources/look', request),
  addSource: (request: Schemas['SourceAdd']) => call<Source>('POST', 'sources', request),
  addHeights: (path: string) => call<Source>('POST', 'sources/folder', { path }),
  checkSource: (id: string) => call<SourceCheck>('POST', `sources/${id}/check`),
  removeSource: (id: string) => call<void>('DELETE', `sources/${id}`),
  register: (request: Schemas['RegistrationRequest']) => call<void>('POST', 'registrations', request),
  undoRegistration: (id: string) => call<void>('DELETE', `registrations/${id}`),
  /** As an address for an <img>. Whoever asks must release it. */
  /** Does nothing if it was done just before. */
  stopRegistration: (id: string) => call<void>('DELETE', `registrations/${id}?only_stop=true`),
  registrationPicture: (id: string, place: number, when: 'before' | 'after', signal: AbortSignal) => pictureAddress(`registrations/${id}/${place}/${when}`, signal),
  beginDrop: () => call<string>('POST', 'drops'),
  dropFile: (batch: string, path: string, file: File) => call<void>('PUT', `drops/${batch}/${name(path)}`, file),
  endDrop: (batch: string) => call<ImportResult[]>('POST', `drops/${batch}`),
  startJobs: (request: Schemas['JobRequest']) => call<Job[]>('POST', 'jobs', request),
  changeJob: (id: string, action: JobAction) => call<void>('POST', `jobs/${id}/${action}`),
  moveJob: (id: string, place: number) => call<void>('PUT', `jobs/${id}/place`, { place }),
  deleteJob: (id: string) => call<void>('DELETE', `jobs/${id}`),
  groups: () => call<Group[]>('GET', 'groups'),
  moveImages: (image_ids: string[], group: GroupChoice) => call<void>('PUT', 'images/group', { image_ids, group }),
  renameGroup: (id: string, name: string) => call<void>('PUT', `groups/${id}`, { name }),
  deleteGroup: (id: string, along: 'nothing' | 'runs' | 'images') => call<void>('DELETE', `groups/${id}?along=${along}`),
  workflows: () => call<Workflow[]>('GET', 'workflows'),
  workflowItems: (id: string) => call<WorkflowItem[]>('GET', `workflows/${id}/items`),
  addWorkflow: (group: GroupChoice, plan: WorkflowPlan) => call<Workflow>('POST', 'workflows', { group, plan }),
  changeWorkflow: (id: string, plan: WorkflowPlan) => call<Workflow>('PUT', `workflows/${id}`, plan),
  previewWorkflow: (plan: WorkflowPlan) => call<Schemas['WorkflowPreview']>('POST', 'workflows/preview', plan),
  actOnWorkflow: (id: string, action: Schemas['WorkflowAction']) => call<void>('POST', `workflows/${id}/${action}`),
  removeWorkflow: (id: string) => call<void>('DELETE', `workflows/${id}`),
  catalogFolders: () => call<CatalogFolder[]>('GET', 'catalog/folders'),
  addCatalogFolder: (path: string, home: boolean) => call<void>('POST', 'catalog/folders', { path, home }),
  setCatalogHome: (id: string) => call<void>('PUT', `catalog/folders/${id}/home`),
  lookAtCatalogFolder: (id: string) => call<void>('POST', `catalog/folders/${id}/look`),
  removeCatalogFolder: (id: string) => call<void>('DELETE', `catalog/folders/${id}`),
  searchCatalog: (request: CatalogSearch) => call<Schemas['CatalogFound']>('POST', 'catalog/search', request),
  importFromCatalog: (ids: string[]) => call<ImportResult[]>('POST', 'catalog/import', { ids }),
  backup: (path: string, with_images: boolean) => call<void>('POST', 'backup', { path, with_images }),
  restore: (path: string) => call<void>('POST', 'restore', { path }),
  exportTraining: (folder: string) => call<Schemas['TrainingExport']>('POST', 'training', { folder }),
  algorithms: () => call<Algorithms>('GET', 'algorithms'),
  chooseAlgorithm: (name: string) => call<void>('PUT', 'algorithms', { name }),
  detectors: () => call<OwnTraining>('GET', 'detectors'),
  train: (satellite: OwnDetector['satellite']) => call<void>('POST', 'detectors/training', { satellite }),
  stopTraining: () => call<void>('DELETE', 'detectors/training'),
  useVersion: (satellite: OwnDetector['satellite'], id: string | null) => call<void>('PUT', 'detectors/in-use', { satellite, id }),
  selfTest: () => call<void>('POST', 'self-test'),
  saveLog: (path: string) => call<void>('POST', 'support', { path }),
  setLanguage: (language: 'en' | 'he') => call<void>('PUT', 'language', { language }),
  setOnline: (on: boolean) => call<void>('PUT', 'online', { on }),
  setExtraShapefiles: (on: boolean) => call<void>('PUT', 'extra-shapefiles', { on }),
  limitProcessor: (share: Status['processor']) => call<void>('PUT', 'processor', { share }),
  search: (request: SearchRequest) => call<FoundImage[]>('POST', 'search', request),
  earlier: (id: string) => call<FoundImage | null>('GET', `search/${id}/earlier`),
  downloadSize: (id: string) => call<number>('GET', `search/${id}/size`),
  download: (ids: string[]) => call<void>('POST', 'downloads', { ids }),
  removeDownload: (id: string) => call<void>('DELETE', `downloads/${id}`),
  loadArea: (path: string) => call<Schemas['LoadedArea']>('POST', 'area', { path }),
  aisLayers: () => call<AisLayer[]>('GET', 'ais'),
  aisTargets: () => call<GeoJSON.FeatureCollection<GeoJSON.Point>>('GET', 'ais/targets'),
  lookAtAis: (path: string, columns: AisColumns | null, day_first: boolean) => call<AisFile>('POST', 'ais/look', { path, columns, day_first }),
  addAis: (request: Schemas['AisImport']) => call<AisLayer>('POST', 'ais', request),
  removeAis: (id: string) => call<void>('DELETE', `ais/${id}`),
  aisNear: (target: string) => call<Schemas['AisCandidate'][]>('GET', `targets/${target}/ais`),
  /** How to show the part of a picture that is in sight: west, south, east, north. */
  levels: (picture: string, seen: [number, number, number, number], signal: AbortSignal) => {
    const [west, east] = [seen[0], seen[2]].map((v) => Math.max(-180, Math.min(180, v)));
    const [south, north] = [seen[1], seen[3]].map((v) => Math.max(-85, Math.min(85, v)));
    return call<Schemas['Levels'] | null>('GET', `images/${picture}?west=${west}&south=${south}&east=${east}&north=${north}`, undefined, signal);
  },
  chooseAis: (target: string, choice: Schemas['AisChoice']) => call<Target>('PUT', `targets/${target}/ais`, choice),
  close: () => call<void>('POST', 'close'),
  targets: () => call<GeoJSON.FeatureCollection<GeoJSON.Point>>('GET', 'targets'),
  target: (id: string) => call<Target>('GET', `targets/${id}`),
  setFixed: (id: string, fixed: boolean) => call<Target>('POST', `targets/${id}/fixed`, { fixed }),
  changeTarget: (id: string, change: { line?: Line; outline?: Ring; note?: string; target_type?: string }) => call<Target>('PATCH', `targets/${id}`, change),
  /** Both save all or nothing. The first answers with what the second needs to undo it. */
  setMotion: (ids: string[], motion: Target['motion']) => call<Schemas['MotionBefore'][]>('PUT', 'targets/motion', { ids, motion }),
  takeMotionBack: (before: Schemas['MotionBefore'][]) => call<void>('PUT', 'targets/motion/before', before),
  drawTarget: (image_id: string, drawn: { line: Line } | { outline: Ring }, target_type?: string) => call<Target>('POST', 'targets', { image_id, target_type, ...drawn }),
  decide: (ids: string[], review: Target['review']) => call<void>('PATCH', 'targets', { ids, review }),
  insightAreas: () => call<AreaImages[]>('GET', 'insights'),
  insights: (image_ids: string[], area: Polygon | null) => call<Insights>('POST', 'insights', { image_ids, area }),
  writeReport: (image_ids: string[], area: Polygon | null) => call<Schemas['Report']>('POST', 'insights/report', { image_ids, area }),
  savePdf: (name: string, path: string) => call<void>('POST', `insights/report/${encodeURIComponent(name)}/pdf`, { path }),
  openReport: (name: string) => call<void>('POST', `insights/report/${encodeURIComponent(name)}`),
  setCutoff: (id: string, cutoff: number) => call<void>('PUT', `images/${id}/cutoff`, { cutoff }),
};

/** Asks the assistant. Hears each step, and gives the answer. */
export async function ask(question: Schemas['ChatQuestion'], hear: (step: ChatStep['step']) => void, signal: AbortSignal): Promise<ChatAnswer> {
  const answer = await fetch('/api/chat', { method: 'POST', signal, headers: { ...SIGNED, 'content-type': 'application/json' }, body: JSON.stringify(question) }).catch(() => null);
  if (!answer?.ok || !answer.body) throw new Problem(answer ? t`This did not work. Ask again.` : LOST);
  const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) throw new Problem(LOST);
    text += value;
    const lines = text.split('\n');
    text = lines.pop()!;
    for (const line of lines) {
      const said: ChatStep = JSON.parse(line);
      if (said.answer) return said.answer;
      if (said.step === 'failed') throw new Problem(said.problem ?? t`This did not work. Ask again.`);
      hear(said.step);
    }
  }
}

/** Follows the service, and connects again after a break. An EventSource could not send the key. */
export function follow(hear: (now: Now) => void, lost: (yes: boolean) => void): () => void {
  const end = new AbortController();
  const listen = async () => {
    const answer = await fetch('/api/events', { headers: SIGNED, signal: end.signal, cache: 'no-store' });
    if (!answer.ok || !answer.body) throw new Problem(LOST);
    const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
    let text = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      text += value;
      const parts = text.split('\n\n');
      text = parts.pop()!;
      for (const part of parts) {
        if (!part.startsWith('data: ')) continue;
        lost(false);
        hear(JSON.parse(part.slice(6)));
      }
    }
  };
  void (async () => {
    while (!end.signal.aborted) {
      await listen().catch(() => undefined);
      if (end.signal.aborted) return;
      lost(true);
      await new Promise((again) => setTimeout(again, 2000));
    }
  })();
  return () => end.abort();
}

/** A picture of a target, as an address for an <img>. Whoever asks must release it. */
export const cropAddress = (id: string, at: number[], signal: AbortSignal) => pictureAddress(`targets/${id}/crop?at=${at.join()}`, signal);

async function pictureAddress(path: string, signal: AbortSignal): Promise<string> {
  const answer = await fetch(`/api/${path}`, { headers: SIGNED, signal });
  if (!answer.ok || answer.status === 204) throw new Problem('no picture');
  return URL.createObjectURL(await answer.blob());
}
