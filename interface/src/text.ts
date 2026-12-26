// Every word the operator reads, so that another language needs only another file (UI-10).
import type { ChatAnswer, ChatStep, Image, Ship } from './api';

export const APP = 'Navalytics';
export const percent = (share: number) => `${Math.round(share * 100)}%`;
export const many = (count: number, one: string, more = `${one}s`) => `${count.toLocaleString('en')} ${count === 1 ? one : more}`;

export const SATELLITE: Record<Image['satellite'], string> = {
  S1: 'Sentinel-1', S2: 'Sentinel-2', L8: 'Landsat 8', L9: 'Landsat 9',
};
/** A detector serves both Landsat satellites. */
export const DETECTOR: Record<Image['satellite'], string> = { ...SATELLITE, L8: 'Landsat', L9: 'Landsat' };
/** What a job will do with each satellite (DET-1). */
export const WORKFLOW: Record<Image['satellite'], string> = {
  S1: 'Radar workflow: detection in VV and VH, platforms, wakes beside the ship',
  S2: 'Optical workflow: detection in 9 bands, clouds, surf, wakes behind the ship',
  L8: 'Landsat workflow: detection with a second look, clouds, surf, wakes behind the ship',
  L9: 'Landsat workflow: detection with a second look, clouds, surf, wakes behind the ship',
};
export const STATE: Record<Image['state'], { sign: string; name: string }> = {
  new: { sign: '○', name: 'new' },
  queued: { sign: '…', name: 'queued' },
  running: { sign: '▶', name: 'running' },
  paused: { sign: '❚❚', name: 'paused' },
  stopped: { sign: '■', name: 'stopped' },
  failed: { sign: '!', name: 'failed' },
  needs_review: { sign: '◆', name: 'needs review' },
  reviewed: { sign: '✓', name: 'reviewed' },
};
export const VIEW: Record<string, string> = { true: 'True colour', nir: 'Near infrared', vv: 'VV', vh: 'VH' };
export const REVIEW: Record<Ship['review'], string> = {
  unreviewed: 'to review', accepted: 'accepted', edited: 'changed by you', declined: 'declined',
};
export const REMOVED: Record<string, string> = {
  land: 'It lies on land', shore_wave: 'It looks like a breaking wave', cloud: 'Clouds cover this place', score: 'Its score is below your lowest score', fixed_object: 'A platform or other fixed object is here',
};
export const FLAG: Record<string, string> = {
  near_cloud: 'clouds nearby', below_tested_size: 'smaller than the ships in the tests', glint: 'in sun glint', dust: 'in dust or haze', interference: 'on a stripe of radar interference', high_object: 'may be a small cloud or an aircraft',
  near_shore: 'less than 1 km from shore', no_coastline: 'no coastline data here',
  no_earlier_image: 'no earlier image, may be a platform', incomplete: 'from a stopped job',
};

export const AIS: Record<NonNullable<Ship['ais_status']>, string> = {
  matched: 'matched', ambiguous: 'more than one ship fits', no_match: 'no AIS ship here', unreliable: 'AIS cannot be trusted here', no_coverage: 'no AIS near here',
};
/** What became of an AIS ship in an image. */
export const AIS_SHIP: Record<string, string> = {
  matched: 'matched with a detection', ambiguous: 'more than one detection fits', missed: 'no ship was detected here', unused: 'not expected to be visible', rejected: 'false position', untimed: 'no time in the file, so it is not compared',
};
export const FALSE: Record<string, string> = {
  jumped: 'it jumps from place to place', circled: 'it sails in circles', on_land: 'it is on land', stacked: 'many ships claim this point',
};
export const TYPE: Record<string, string> = { sar: 'search and rescue' };
/** How the app knows whether a ship moves. */
export const BASIS: Record<Ship['motion_by'], string> = {
  wake: 'From its wake', no_wake: 'No wake was found', no_search: 'It could not be checked, so it counts as standing', bands: 'Measured between the colours of the image',
  model: 'Estimated from the ship and its wake', ais: 'From AIS', operator: 'Set by you',
};

export const CHAT_IDEAS = ['How many ships were found in each image?', 'Which are the 5 longest ships?', 'What is usual in this area?', 'How do I compare with AIS?'];
export const CHAT_STEP: Record<ChatStep['step'], string> = {
  starting: 'Starting. The first question takes longer.', thinking: 'Thinking…', looking: 'Looking it up…', checking: 'Checking the answer…', done: '', failed: '',
};
export const BASIS_OF_ANSWER: Record<ChatAnswer['basis'], string> = {
  data: 'Looked up: ', no_data: 'Not from your data. ', question: 'It asks, so that it does not have to guess. ', withheld: 'Its answer failed a check, so it is not shown. ',
};
const LOOKUP: Record<ChatAnswer['lookups'][number]['name'], string> = {
  overview: 'the whole library', count_ships: 'number of ships', list_ships: 'list of ships', ship_details: 'one ship', list_images: 'list of images', area_insights: 'the insights of the area', guide: 'the guide', calculate: 'worked out', not_in_data: '',
};
const ORDERING = ['limit', 'largest_first', 'ship'];
/** What an answer rests on, such as "number of ships (motion moving): 14". */
export function lookupWords(lookups: ChatAnswer['lookups']): string {
  const words = lookups.filter((l) => l.name !== 'not_in_data').map(({ name, choices, found }) => {
    if (name === 'calculate') return `${LOOKUP[name]} (${choices.what} of ${choices.a} and ${choices.b})`;
    const chosen = Object.entries(choices).filter(([key]) => !ORDERING.includes(key)).map(([key, value]) => `${key.replaceAll('_', ' ')} ${String(value).replaceAll('_', ' ')}`);
    return `${LOOKUP[name]}${chosen.length ? ` (${chosen.join(', ')})` : ''}${found == null ? '' : `: ${found.toLocaleString('en')}`}`;
  });
  return words.length ? `${[...new Set(words)].join('; ')}.` : '';
}

export const time = (utc: string) => `${utc.slice(0, 10)} ${utc.slice(11, 16)}`;
export function duration(seconds: number): string {
  if (seconds < 60) return 'less than a minute';
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? many(minutes, 'minute') : `${(minutes / 60).toFixed(1)} hours`;
}
