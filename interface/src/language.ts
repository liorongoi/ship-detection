// The language of the page. English is written in the code, and he.ts holds the Hebrew for it (UI-10).
import { HEBREW, NOUNS } from './he';

export type Language = 'en' | 'he';
/** The service writes the chosen language into the page. Another choice loads the page again. */
export const language: Language = document.documentElement.lang === 'he' ? 'he' : 'en';
export const rtl = language === 'he';

/** Names, dates and paths read from left to right, also inside a Hebrew sentence. */
export const leftToRight = (value: string) => (rtl && value && !/[א-ת\u2066-\u2069]/.test(value) ? `\u2068${value}\u2069` : value);

/** Fixed words, such as t`${many} added`. Each has its Hebrew in he.ts under '{0} added'. */
export function t(parts: TemplateStringsArray, ...values: (string | number)[]): string {
  if (!rtl) return parts.reduce((all, part, i) => `${all}${values[i - 1]}${part}`);
  const key = parts.reduce((all, part, i) => `${all}{${i - 1}}${part}`);
  const text = (HEBREW[key] ?? key).replace(/\{(\d)\}/g, (_, i) => { const value = values[Number(i)]!; return typeof value === 'string' ? leftToRight(value) : String(value); });
  // A hyphen stands between a prefix and a number or a name, but not before a Hebrew word.
  return text.replace(/(^|[\s(])([ובלמהשכ]{1,2})-(?=\u2068?[א-ת])/g, '$1$2');
}

/** A word that the service gives, such as the type of a target. */
export const word = (english: string) => (rtl ? HEBREW[english] ?? english : english);

export function many(count: number, one: string, more = `${one}s`): string {
  const noun = NOUNS[one];
  if (rtl && noun) return count === 1 ? noun[0] : `${count.toLocaleString('en')} ${noun[1]}`;
  return `${count.toLocaleString('en')} ${count === 1 ? one : more}`;
}
