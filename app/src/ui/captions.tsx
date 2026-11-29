/**
 * Caption rendering. Finals are confirmed text. The partial caption is provisional: italic,
 * muted and labelled "Live", and hidden from screen readers (never announced). Gaps are shown
 * inline and never filled with text.
 */

import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { LiveGap } from '../domain/recording';
import { isApproximateTiming, type TimestampSource } from '../domain/types';
import { t, tDynamic } from '../i18n/strings';
import { useApp } from '../state/AppContext';
import { BASE_CAPTION_SIZE, CAPTION_LINE_HEIGHT_RATIO } from './theme';

export function formatTime(iso: string | null, timeZone?: string): string {
  if (!iso) {
    return '';
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  try {
    return date.toLocaleTimeString(undefined, {
      hour: '2-digit',
      minute: '2-digit',
      timeZone,
    });
  } catch {
    return date.toISOString().slice(11, 16);
  }
}

function useCaptionStyle(): { fontSize: number; lineHeight: number } {
  const { prefs } = useApp();
  const fontSize = BASE_CAPTION_SIZE * prefs.captionScale;
  return {
    fontSize,
    lineHeight: Math.round(fontSize * CAPTION_LINE_HEIGHT_RATIO),
  };
}

export function FinalCaption({
  text,
  startedAt,
  timestampSource,
  edited = false,
  timeZone,
  testID,
}: {
  text: string;
  startedAt: string | null;
  timestampSource: TimestampSource;
  edited?: boolean;
  timeZone?: string;
  testID?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  const caption = useCaptionStyle();
  const time = formatTime(startedAt, timeZone);
  const approx = isApproximateTiming(timestampSource);
  const meta = [
    time && (approx ? `~${time}` : time),
    edited ? t('detail.edited') : null,
  ]
    .filter(Boolean)
    .join(' \u00B7 ');
  const spokenMeta = [
    time ? (approx ? `${time}, ${t('detail.approxTime')}` : time) : null,
    edited ? t('detail.edited') : null,
  ]
    .filter(Boolean)
    .join(', ');
  return (
    <View
      style={styles.item}
      accessible
      accessibilityLabel={spokenMeta ? `${text}. ${spokenMeta}` : text}
      testID={testID}
    >
      {meta ? (
        <Text style={[styles.meta, { color: palette.textMuted }]}>{meta}</Text>
      ) : null}
      <Text style={[caption, { color: palette.text }]}>{text}</Text>
    </View>
  );
}

export function PartialCaption({ text }: { text: string }): React.JSX.Element {
  const { palette } = useApp();
  const caption = useCaptionStyle();
  return (
    <View
      style={[styles.item, styles.partial, { borderColor: palette.border }]}
      // Partial captions change constantly and are never announced (steering policy).
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      testID="partial-caption"
    >
      <Text style={[styles.liveLabel, { color: palette.textMuted }]}>
        {t('recording.live')}
      </Text>
      <Text style={[caption, styles.italic, { color: palette.provisional }]}>
        {text}
      </Text>
    </View>
  );
}

export function GapMarker({
  gap,
  timeZone,
}: {
  gap: Pick<LiveGap, 'reason' | 'startedAt' | 'endedAt'>;
  timeZone?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  const reason = tDynamic(`gap.reason.${gap.reason}`, 'gap.reason.unknown');
  const start = formatTime(gap.startedAt, timeZone);
  const end = gap.endedAt ? formatTime(gap.endedAt, timeZone) : null;
  const title = end ? t('gap.label') : t('gap.ongoing');
  const range = end ? `${start}\u2013${end}` : start;
  return (
    <View
      style={[
        styles.gap,
        { borderColor: palette.border, backgroundColor: palette.surface },
      ]}
      accessible
      accessibilityLabel={`${title}, ${range}, ${reason}`}
      testID="gap-marker"
    >
      <Text style={[styles.gapTitle, { color: palette.text }]}>
        {'\u2298 '}
        {title} {range}
      </Text>
      <Text style={[styles.meta, { color: palette.textMuted }]}>{reason}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  item: { paddingVertical: 8, gap: 2 },
  partial: { borderLeftWidth: 4, borderStyle: 'dashed', paddingLeft: 10 },
  italic: { fontStyle: 'italic' },
  meta: { fontSize: 15, lineHeight: 22 },
  liveLabel: { fontSize: 14, fontWeight: '700', textTransform: 'uppercase' },
  gap: {
    borderWidth: 2,
    borderStyle: 'dashed',
    borderRadius: 10,
    padding: 10,
    marginVertical: 6,
  },
  gapTitle: { fontSize: 17, fontWeight: '700', lineHeight: 25 },
});
