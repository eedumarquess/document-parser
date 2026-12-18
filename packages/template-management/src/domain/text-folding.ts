/**
 * Case/accent-insensitive text folding that keeps a map back to the original text, so
 * labels can be searched in folded form while values are sliced from the original.
 */

const foldChar = (char: string): string => char.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

export const foldForMatching = (text: string): string =>
  text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim();

export type FoldedText = {
  original: string;
  folded: string;
  /** folded index -> original index */
  originIndex: number[];
};

export const foldWithIndex = (original: string): FoldedText => {
  let folded = '';
  const originIndex: number[] = [];
  let index = 0;
  for (const char of original) {
    const out = foldChar(char);
    for (let i = 0; i < out.length; i += 1) {
      originIndex.push(index);
    }
    folded += out;
    index += char.length;
  }
  return { original, folded, originIndex };
};

/** Original substring for the folded range [start, end). */
export const sliceOriginal = (text: FoldedText, start: number, end: number): string => {
  if (end <= start) {
    return '';
  }
  const from = text.originIndex[start];
  const lastIndex = text.originIndex[end - 1];
  const lastChar = String.fromCodePoint(text.original.codePointAt(lastIndex) ?? 0);
  return text.original.slice(from, lastIndex + lastChar.length);
};

const escapeRegExp = (value: string): string => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Regex source for a phrase in folded text: words separated by any whitespace, whole-word bounded. */
export const phrasePattern = (phrase: string): string => {
  const words = foldForMatching(phrase).split(' ').filter(Boolean).map(escapeRegExp);
  return `(?<![\\p{L}\\p{N}])${words.join('\\s+')}(?![\\p{L}\\p{N}])`;
};

export const containsPhrase = (foldedText: string, phrase: string): boolean =>
  new RegExp(phrasePattern(phrase), 'u').test(foldedText);
