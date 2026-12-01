/**
 * Accessible building blocks. Touch targets meet the steering minimums (48 dp/pt, 56 for
 * recording controls); text scales with the system font size; state is conveyed by text and
 * shape as well as colour.
 */

import React, { useEffect } from 'react';
import {
  AccessibilityInfo,
  ActivityIndicator,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type StyleProp,
  type ViewStyle,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { t } from '../i18n/strings';
import { useApp } from '../state/AppContext';
import { TOUCH } from './theme';

export function Screen({
  children,
  scroll = true,
  testID,
}: {
  children: React.ReactNode;
  scroll?: boolean;
  testID?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  const body = scroll ? (
    <ScrollView
      contentContainerStyle={styles.content}
      keyboardShouldPersistTaps="handled"
    >
      {children}
    </ScrollView>
  ) : (
    <View style={[styles.content, styles.fill]}>{children}</View>
  );
  return (
    <SafeAreaView
      style={[styles.fill, { backgroundColor: palette.background }]}
      testID={testID}
    >
      {body}
    </SafeAreaView>
  );
}

export function Heading({ children }: { children: string }): React.JSX.Element {
  const { palette } = useApp();
  return (
    <Text
      accessibilityRole="header"
      style={[styles.heading, { color: palette.text }]}
    >
      {children}
    </Text>
  );
}

export function Body({
  children,
  muted = false,
  live = false,
}: {
  children: React.ReactNode;
  muted?: boolean;
  /** Announce changes politely (for example a value that a nearby control changes). */
  live?: boolean;
}): React.JSX.Element {
  const { palette } = useApp();
  return (
    <Text
      accessibilityLiveRegion={live ? 'polite' : undefined}
      style={[styles.body, { color: muted ? palette.textMuted : palette.text }]}
    >
      {children}
    </Text>
  );
}

type ButtonKind = 'primary' | 'secondary' | 'danger';

export function Button({
  label,
  a11yLabel,
  hint,
  onPress,
  kind = 'primary',
  disabled = false,
  selected,
  large = false,
  testID,
  style,
}: {
  label: string;
  /** Screen-reader label when the visible label needs context (defaults to the label). */
  a11yLabel?: string;
  hint?: string;
  onPress: () => void;
  kind?: ButtonKind;
  disabled?: boolean;
  /** For choices (for example the language): announced as selected and marked with a tick. */
  selected?: boolean;
  /** Recording controls use the larger 56 dp/pt target. */
  large?: boolean;
  testID?: string;
  style?: StyleProp<ViewStyle>;
}): React.JSX.Element {
  const { palette } = useApp();
  // Disabled: muted text on the surface colour with a dashed border. It stays readable
  // (textMuted on surface meets the theme's text contrast target) instead of fading out.
  const background = disabled
    ? palette.surface
    : kind === 'primary'
    ? palette.primary
    : kind === 'danger'
    ? palette.danger
    : palette.surface;
  const foreground = disabled
    ? palette.textMuted
    : kind === 'primary'
    ? palette.onPrimary
    : kind === 'danger'
    ? palette.onDanger
    : palette.text;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={a11yLabel ?? label}
      accessibilityHint={hint}
      accessibilityState={
        selected === undefined ? { disabled } : { disabled, selected }
      }
      disabled={disabled}
      onPress={onPress}
      testID={testID}
      style={({ pressed }) => [
        styles.button,
        {
          minHeight: large ? TOUCH.recordingControl : TOUCH.min,
          minWidth: large ? TOUCH.recordingControl : TOUCH.min,
          backgroundColor: background,
          borderColor: palette.border,
          borderStyle: disabled ? 'dashed' : 'solid',
          opacity: pressed && !disabled ? 0.8 : 1,
        },
        style,
      ]}
    >
      <Text style={[styles.buttonText, { color: foreground }]}>
        {selected ? `${label} \u2713` : label}
      </Text>
    </Pressable>
  );
}

export function Toggle({
  label,
  value,
  onChange,
  testID,
}: {
  label: string;
  value: boolean;
  onChange: (value: boolean) => void;
  testID?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  return (
    <Pressable
      accessibilityRole="switch"
      accessibilityLabel={label}
      accessibilityState={{ checked: value }}
      onPress={() => onChange(!value)}
      testID={testID}
      style={[styles.toggle, { borderColor: palette.border }]}
    >
      <Text style={[styles.body, styles.toggleLabel, { color: palette.text }]}>
        {label}
      </Text>
      {/* Shape and text, not only colour: a filled box with "On", an empty one with "Off". */}
      <View
        style={[
          styles.toggleBox,
          {
            borderColor: palette.border,
            backgroundColor: value ? palette.primary : 'transparent',
          },
        ]}
      >
        <Text
          style={[
            styles.toggleState,
            { color: value ? palette.onPrimary : palette.text },
          ]}
        >
          {value ? t('common.on') : t('common.off')}
        </Text>
      </View>
    </Pressable>
  );
}

/** Persistent banner for interruptions, gaps, offline and errors. */
export function Banner({
  message,
  tone = 'warning',
  testID,
}: {
  message: string;
  tone?: 'warning' | 'danger';
  testID?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  const danger = tone === 'danger';
  // Android announces through the live region. iOS has no live regions, so announce there.
  useEffect(() => {
    if (Platform.OS === 'ios') {
      AccessibilityInfo.announceForAccessibility(message);
    }
  }, [message]);
  return (
    <View
      accessible
      accessibilityRole="alert"
      accessibilityLabel={message}
      accessibilityLiveRegion="assertive"
      testID={testID}
      style={[
        styles.banner,
        {
          backgroundColor: danger ? palette.danger : palette.warningSurface,
          borderColor: palette.border,
        },
      ]}
    >
      <Text
        style={[
          styles.bannerText,
          { color: danger ? palette.onDanger : palette.onWarning },
        ]}
      >
        {'\u26A0 '}
        {message}
      </Text>
    </View>
  );
}

/** Labelled text input; the label is visible and read by screen readers. */
export function TextField({
  label,
  value,
  onChangeText,
  multiline = false,
  testID,
}: {
  label: string;
  value: string;
  onChangeText: (value: string) => void;
  multiline?: boolean;
  testID?: string;
}): React.JSX.Element {
  const { palette } = useApp();
  return (
    <View style={styles.field}>
      <Text style={[styles.fieldLabel, { color: palette.text }]}>{label}</Text>
      <TextInput
        accessibilityLabel={label}
        value={value}
        onChangeText={onChangeText}
        multiline={multiline}
        testID={testID}
        style={[
          styles.fieldInput,
          {
            color: palette.text,
            borderColor: palette.border,
            backgroundColor: palette.surface,
          },
        ]}
      />
    </View>
  );
}

export function Loading(): React.JSX.Element {
  const { palette } = useApp();
  return (
    <View
      style={styles.center}
      accessible
      accessibilityLabel={t('common.loading')}
      accessibilityLiveRegion="polite"
    >
      <ActivityIndicator color={palette.primary} size="large" />
      <Body muted>{t('common.loading')}</Body>
    </View>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}): React.JSX.Element {
  return (
    <View style={styles.center}>
      <Banner message={message} tone="danger" />
      {onRetry ? (
        <Button label={t('common.retry')} onPress={onRetry} kind="secondary" />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  field: { gap: 4 },
  fieldLabel: { fontSize: 16, fontWeight: '700' },
  fieldInput: {
    borderWidth: 2,
    borderRadius: 8,
    padding: 12,
    fontSize: 18,
    minHeight: TOUCH.min,
  },
  fill: { flex: 1 },
  content: { padding: 16, gap: 16 },
  center: { alignItems: 'stretch', gap: 12, paddingVertical: 24 },
  // Line height at least 1.5 times the size: titles can be Indic user text with stacked marks.
  heading: { fontSize: 28, fontWeight: '700', lineHeight: 42 },
  body: { fontSize: 18, lineHeight: 27 },
  button: {
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: 12,
    borderWidth: 2,
    paddingHorizontal: 20,
    paddingVertical: 12,
  },
  buttonText: { fontSize: 18, fontWeight: '700', textAlign: 'center' },
  toggle: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: TOUCH.min,
    borderBottomWidth: 1,
    paddingVertical: 8,
    gap: 12,
  },
  toggleLabel: { flex: 1 },
  toggleBox: {
    minWidth: 64,
    minHeight: 36,
    borderRadius: 8,
    borderWidth: 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  toggleState: { fontSize: 16, fontWeight: '700' },
  banner: { borderRadius: 12, borderWidth: 2, padding: 14 },
  bannerText: { fontSize: 18, fontWeight: '700', lineHeight: 26 },
});
