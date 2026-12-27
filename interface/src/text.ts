// Every word the operator reads, so that another language needs only another file (UI-10).
import type { ChatAnswer, ChatStep, Image, Target } from './api';
import { leftToRight, many, t, word } from './language';

export const APP = 'VISINT Baseline';
export const percent = (share: number) => `${Math.round(share * 100)}%`;

export const SATELLITE: Record<Image['satellite'], string> = {
  S1: 'Sentinel-1', S2: 'Sentinel-2', L8: 'Landsat 8', L9: 'Landsat 9',
};
/** A detector serves both Landsat satellites. */
export const DETECTOR: Record<Image['satellite'], string> = { ...SATELLITE, L8: 'Landsat', L9: 'Landsat' };
/** What a job will do with each satellite (DET-1). */
export const WORKFLOW: Record<Image['satellite'], string> = {
  S1: t`Radar workflow: detection in VV and VH, platforms, wakes beside the target`,
  S2: t`Optical workflow: detection in 9 bands, clouds, surf, wakes behind the target`,
  L8: t`Landsat workflow: detection with a second look, clouds, surf, wakes behind the target`,
  L9: t`Landsat workflow: detection with a second look, clouds, surf, wakes behind the target`,
};
export const STATE: Record<Image['state'], { sign: string; name: string }> = {
  new: { sign: '○', name: t`new` },
  queued: { sign: '…', name: t`queued` },
  running: { sign: '▶', name: t`running` },
  paused: { sign: '❚❚', name: t`paused` },
  stopped: { sign: '■', name: t`stopped` },
  failed: { sign: '!', name: t`failed` },
  needs_review: { sign: '◆', name: t`needs review` },
  reviewed: { sign: '✓', name: t`reviewed` },
};
export const VIEW: Record<string, string> = { true: t`True colour`, nir: t`Near infrared`, vv: 'VV', vh: 'VH' };
export const REVIEW: Record<Target['review'], string> = {
  unreviewed: t`to review`, accepted: t`accepted`, edited: t`changed by you`, declined: t`declined`,
};
export const REMOVED: Record<string, string> = {
  land: t`It lies on land`, shore_wave: t`It looks like a breaking wave`, cloud: t`Clouds cover this place`, score: t`Its score is below your lowest score`, fixed_object: t`A platform or other fixed object is here`,
};
export const FLAG: Record<string, string> = {
  near_cloud: t`clouds nearby`, below_tested_size: t`smaller than the targets in the tests`, glint: t`in sun glint`, dust: t`in dust or haze`, interference: t`on a stripe of radar interference`, high_object: t`may be a small cloud or an aircraft`,
  near_shore: t`less than 1 km from shore`, no_coastline: t`no coastline data here`,
  no_earlier_image: t`no earlier image, may be a platform`, incomplete: t`from a stopped run`,
};

export const AIS: Record<NonNullable<Target['ais_status']>, string> = {
  matched: t`matched`, ambiguous: t`more than one target fits`, no_match: t`no AIS target here`, unreliable: t`AIS cannot be trusted here`, no_coverage: t`no AIS near here`,
};
/** What became of an AIS target in an image. */
export const AIS_TARGET: Record<string, string> = {
  matched: t`matched with a detection`, ambiguous: t`more than one detection fits`, missed: t`no target was detected here`, unused: t`not expected to be visible`, rejected: t`false position`, untimed: t`no time in the file, so it is not compared`,
};
export const FALSE: Record<string, string> = {
  jumped: t`it jumps from place to place`, circled: t`it sails in circles`, on_land: t`it is on land`, stacked: t`many targets claim this point`,
};
export const TYPE: Record<string, string> = { sar: t`search and rescue` };
/** How the app knows whether a target moves. */
export const BASIS: Record<Target['motion_by'], string> = {
  wake: t`From its wake`, no_wake: t`No wake was found`, no_search: t`It could not be checked, so it counts as standing`, bands: t`Measured between the colours of the image`,
  model: t`Estimated from the target and its wake`, ais: t`From AIS`, operator: t`Set by you`,
};

export const CHAT_IDEAS = [t`How many targets were found in each image?`, t`Which are the 5 longest targets?`, t`What is usual in this area?`, t`How do I compare with AIS?`];
export const CHAT_STEP: Record<ChatStep['step'], string> = {
  starting: t`Starting. The first question takes longer.`, thinking: t`Thinking…`, looking: t`Looking it up…`, checking: t`Checking the answer…`, done: '', failed: '',
};
export const BASIS_OF_ANSWER: Record<ChatAnswer['basis'], string> = {
  data: t`Looked up: `, no_data: t`Not from your data. `, question: t`It asks, so that it does not have to guess. `, withheld: t`Its answer failed a check, so it is not shown. `,
};
const LOOKUP: Record<ChatAnswer['lookups'][number]['name'], string> = {
  overview: t`the whole library`, count_targets: t`number of targets`, list_targets: t`list of targets`, target_details: t`one target`, list_images: t`list of images`, area_insights: t`the insights of the area`, guide: t`the guide`, calculate: t`worked out`, not_in_data: '',
};
const ORDERING = ['limit', 'largest_first', 'target'];
/** What an answer rests on, such as "number of targets (motion moving): 14". */
export function lookupWords(lookups: ChatAnswer['lookups']): string {
  const words = lookups.filter((l) => l.name !== 'not_in_data').map(({ name, choices, found }) => {
    if (name === 'calculate') return t`${LOOKUP[name]} (${word(String(choices.what))} of ${String(choices.a)} and ${String(choices.b)})`;
    const chosen = Object.entries(choices).filter(([key]) => !ORDERING.includes(key)).map(([key, value]) => `${word(key.replaceAll('_', ' '))} ${word(String(value).replaceAll('_', ' '))}`);
    return `${LOOKUP[name]}${chosen.length ? ` (${chosen.join(', ')})` : ''}${found == null ? '' : `: ${found.toLocaleString('en')}`}`;
  });
  return words.length ? `${[...new Set(words)].join('; ')}.` : '';
}

export const time = (utc: string) => leftToRight(`${utc.slice(0, 10)} ${utc.slice(11, 16)}`);
export const coordinates = (lat: number, lon: number) => leftToRight(`${coordinate(lat, 'N', 'S')}, ${coordinate(lon, 'E', 'W')}`);
const coordinate = (value: number, plus: string, minus: string) => `${Math.abs(value).toFixed(4)}° ${value < 0 ? minus : plus}`;
export const metres = (length: number) => t`${Math.round(length)} m`;
/** A round distance, such as those of a scale. */
export const distance = (length: number) => (length < 1000 ? t`${length} m` : t`${length / 1000} km`);
export function duration(seconds: number): string {
  if (seconds < 60) return t`less than a minute`;
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? many(minutes, 'minute') : t`${(minutes / 60).toFixed(1)} hours`;
}
