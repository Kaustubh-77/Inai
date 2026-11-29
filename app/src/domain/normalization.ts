/**
 * Search-text normalisation, version 1. Device twin of
 * backend/src/inai_backend/text_normalization.py; both must pass
 * shared/test-vectors/search-normalization.v1.json. Do not add a second variant.
 */

export const SEARCH_NORM_VERSION = 1;

const VIRAMA_ZWJ = '\u0d4d\u200d';
const LEGACY_CHILLU: ReadonlyArray<[string, string]> = [
  ['\u0d23' + VIRAMA_ZWJ, '\u0d7a'],
  ['\u0d28' + VIRAMA_ZWJ, '\u0d7b'],
  ['\u0d30' + VIRAMA_ZWJ, '\u0d7c'],
  ['\u0d32' + VIRAMA_ZWJ, '\u0d7d'],
  ['\u0d33' + VIRAMA_ZWJ, '\u0d7e'],
  ['\u0d15' + VIRAMA_ZWJ, '\u0d7f'],
];

const FORMAT = /\p{Cf}/u;
const PUNCT_OR_SEPARATOR = /[\p{P}\p{Z}\s]/u;

/**
 * Case folding. JavaScript has no full Unicode case fold; `toLowerCase` plus the folds that
 * differ for the shared vectors' scripts (German sharp s, final sigma) matches Python's
 * `str.casefold` for every character the vectors cover. Indic scripts have no case.
 */
function caseFold(value: string): string {
  return value
    .toLowerCase()
    .replace(/\u00df/g, 'ss')
    .replace(/\u03c2/g, '\u03c3');
}

export function normalizeSearchText(value: string): string {
  let composed = value.normalize('NFC');
  if (composed.includes(VIRAMA_ZWJ)) {
    for (const [legacy, atomic] of LEGACY_CHILLU) {
      composed = composed.split(legacy).join(atomic);
    }
  }
  let kept = '';
  for (const char of composed) {
    if (FORMAT.test(char)) {
      continue;
    }
    kept += PUNCT_OR_SEPARATOR.test(char) ? ' ' : char;
  }
  const folded = caseFold(kept).normalize('NFC');
  return folded.split(/\s+/u).filter(Boolean).join(' ');
}
