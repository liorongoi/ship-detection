// The language of the page. English is written in the code, and he.ts holds the Hebrew for it (UI-10).
import { HEBREW, NOUNS } from './he';

export type Language = 'en' | 'he';
/** The service writes the chosen language into the page. Another choice loads the page again. */
export const language: Language = document.documentElement.lang === 'he' ? 'he' : 'en';
export const rtl = language === 'he';

/** What the plug-in in use finds, one and several, in both languages, and whether it leaves wakes. The service writes it into the page too. */
interface Finds { name: string; noun: { en: [string, string]; he: [string, string, string] }; wakes: boolean }
const given = document.documentElement.dataset.algorithm;
export const finds: Finds | null = given ? JSON.parse(given) as Finds : null;

/** The code says "target" everywhere. This puts the word of the plug-in in its place, as `named` in visint_contracts does. */
export function named(text: string): string {
  if (!finds) return text;
  const { en, he } = finds.noun;
  return text
    .replace(/(\b[Aa] )?(?<![\w/\\.-])([Tt])arget(s?)(?![\w/\\-]|\.\w)/g, (_, article: string | undefined, start: string, more: string) => {
      const noun = en[more ? 1 : 0];
      const before = article ? `${article[0]}${/^[aeiou]/i.test(noun) ? 'n' : ''} ` : '';
      return `${before}${start === 'T' ? noun[0]!.toUpperCase() : noun[0]}${noun.slice(1)}`;
    })
    .replace(/מטר(ות|ה|ת)(?![א-ת])/g, (_, end: string) => ({ ה: he[0], ות: he[1], ת: he[2] })[end]!);
}

/** Names, dates and paths read from left to right, also inside a Hebrew sentence. */
export const leftToRight = (value: string) => (rtl && value && !/[א-ת\u2066-\u2069]/.test(value) ? `\u2068${value}\u2069` : value);

/** Fixed words, such as t`${many} added`. Each has its Hebrew in he.ts under '{0} added'. */
export function t(parts: TemplateStringsArray, ...values: (string | number)[]): string {
  if (!rtl) return parts.map(named).reduce((all, part, i) => `${all}${values[i - 1]}${part}`);
  const key = parts.reduce((all, part, i) => `${all}{${i - 1}}${part}`);
  const text = named(HEBREW[key] ?? key).replace(/\{(\d)\}/g, (_, i) => { const value = values[Number(i)]!; return typeof value === 'string' ? leftToRight(value) : String(value); });
  // A hyphen stands between a prefix and a number or a name, but not before a Hebrew word.
  return text.replace(/(^|[\s(])([ובלמהשכ]{1,2})-(?=\u2068?[א-ת])/g, '$1$2');
}

/** A word that the service gives, such as the type of a target. */
export const word = (english: string) => named(rtl ? HEBREW[english] ?? english : english);

export function many(count: number, one: string, more = `${one}s`): string {
  const noun = NOUNS[one];
  if (rtl && noun) return named(count === 1 ? noun[0] : `${count.toLocaleString('en')} ${noun[1]}`);
  return `${count.toLocaleString('en')} ${named(count === 1 ? one : more)}`;
}
