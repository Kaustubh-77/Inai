/**
 * Themes with contrast targets from the accessibility steering: at least 4.5:1 for text in the
 * standard theme and 7:1 in high-contrast mode, and 3:1 for control borders (checked in
 * `__tests__/domain.test.ts` and `__tests__/privacyA11y.test.tsx`).
 * State is never shown by colour alone; components pair colour with text and shape.
 */

export interface Palette {
  background: string;
  surface: string;
  text: string;
  textMuted: string;
  /** Provisional (partial) captions: also italic and labelled "Live". */
  provisional: string;
  primary: string;
  onPrimary: string;
  danger: string;
  onDanger: string;
  warningSurface: string;
  onWarning: string;
  border: string;
  focus: string;
}

export const standard: Palette = {
  background: '#FFFFFF',
  surface: '#F3F4F6',
  text: '#111827',
  textMuted: '#4B5563',
  provisional: '#4B5563',
  primary: '#1D4ED8',
  onPrimary: '#FFFFFF',
  danger: '#B91C1C',
  onDanger: '#FFFFFF',
  warningSurface: '#FEF3C7',
  onWarning: '#78350F',
  border: '#6B7280',
  focus: '#1D4ED8',
};

export const highContrast: Palette = {
  background: '#000000',
  surface: '#000000',
  text: '#FFFFFF',
  textMuted: '#E5E7EB',
  provisional: '#E5E7EB',
  primary: '#FFFF00',
  onPrimary: '#000000',
  danger: '#FFFFFF',
  onDanger: '#000000',
  warningSurface: '#FFFF00',
  onWarning: '#000000',
  border: '#FFFFFF',
  focus: '#FFFF00',
};

/** Text pairs that must meet the theme's contrast target. */
export const TEXT_PAIRS: ReadonlyArray<[keyof Palette, keyof Palette]> = [
  ['text', 'background'],
  ['text', 'surface'],
  ['textMuted', 'background'],
  ['textMuted', 'surface'],
  ['provisional', 'background'],
  ['onPrimary', 'primary'],
  ['onDanger', 'danger'],
  ['onWarning', 'warningSurface'],
];

/** Minimum touch targets (dp/pt) from the accessibility steering. */
export const TOUCH = { min: 48, recordingControl: 56 } as const;

export const CAPTION_SCALE = { min: 1, max: 2, step: 0.25 } as const;

export const BASE_CAPTION_SIZE = 22;
/** Generous line height for Indic scripts (stacked vowel signs and conjuncts). */
export const CAPTION_LINE_HEIGHT_RATIO = 1.5;

function channel(hex: string, offset: number): number {
  const value = parseInt(hex.slice(offset, offset + 2), 16) / 255;
  return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  return (
    0.2126 * channel(hex, 1) +
    0.7152 * channel(hex, 3) +
    0.0722 * channel(hex, 5)
  );
}

export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
