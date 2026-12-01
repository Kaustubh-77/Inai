/**
 * UI strings. Initial UI locales are an open decision; English is the only bundle so far.
 * Every user-visible string goes through `t()` so locales can be added without code changes.
 */

const en = {
  'app.name': 'Inai',
  'app.promise': 'Every conversation deserves to be understood.',

  'common.retry': 'Try again',
  'common.continue': 'Continue',
  'common.cancel': 'Cancel',
  'common.back': 'Back',
  'common.loading': 'Loading',
  'common.offline': 'You are offline. Showing what is saved on this device.',
  'common.error': 'Something went wrong. Please try again.',
  'common.on': 'On',
  'common.off': 'Off',

  'onboarding.title': 'Live captions for the conversations around you',
  'onboarding.body1':
    'Inai turns speech near you into text. It starts only when you press Start and shows clearly while it is listening.',
  'onboarding.body2':
    'Captions can be wrong. Inai does not identify speakers. Text in grey and marked "Live" may still change.',
  'onboarding.body3':
    'Inai keeps the text only. Audio is sent to a speech recognition service to create captions and is not saved by Inai.',

  'signin.title': 'Sign in',
  'signin.unconfigured':
    'Sign-in is not set up in this build yet, so recording and history are unavailable.',
  'signin.button': 'Sign in',

  'consent.title': 'Before you start',
  'consent.privacy':
    'Inai stores transcript text on our servers so you can read it later. You can export or delete it at any time.',
  'consent.bystanders':
    'Inai may transcribe people nearby. Tell them you are using captions and follow the rules where you are.',
  'consent.accept': 'I understand',
  'consent.checkFailed':
    'Could not check your acknowledgement with the server. Check your connection and try again.',
  'consent.saveFailed':
    'Your acknowledgement could not be saved. Check your connection and try again.',

  'home.title': 'Inai',
  'home.startConversation': 'Start conversation',
  'home.startConversationHint': 'Starts live captions for one conversation',
  'home.startDay': 'Start my day',
  'home.startDayHint':
    'Listens through the day and splits speech into conversations',
  'home.history': 'History',
  'home.settings': 'Settings',
  'home.noLanguages':
    'Recording is not available yet: no language has been verified for live captions.',
  'home.activeElsewhere': 'A recording is active on another device or session.',
  'home.endPaused': 'End that recording',

  'permission.title': 'Microphone access',
  'permission.explain':
    'Inai needs the microphone to hear speech and show captions. It listens only while recording is on and shows a recording indicator.',
  'permission.allow': 'Allow microphone',
  'permission.denied':
    'Microphone access is off. Turn it on in your device settings to record.',
  'permission.openSettings': 'Open settings',
  'permission.engineUnavailable': 'Recording is not available in this build.',

  'recording.title': 'Live captions',
  'recording.state.idle': 'Not recording',
  'recording.state.starting': 'Starting',
  'recording.state.recording': 'Recording',
  'recording.state.paused': 'Paused',
  'recording.state.interrupted': 'Recording interrupted',
  'recording.state.reconnecting': 'Reconnecting. Still listening.',
  'recording.state.stopping': 'Stopping',
  'recording.state.stopped': 'Stopped',
  'recording.state.failed': 'Recording stopped because of an error',
  'recording.pause': 'Pause',
  'recording.resume': 'Resume',
  'recording.stop': 'Stop',
  'recording.newConversation': 'New conversation',
  'recording.live': 'Live',
  'recording.waiting': 'Captions will appear here when someone speaks.',
  'recording.resumeNeedsYou': 'Tap Resume to continue recording.',
  'recording.language': 'Language',
  'recording.languageActive': 'Captions in {language}',
  'recording.viewTranscript': 'View saved transcript',
  'recording.viewDay': 'View this day',
  'recording.endDay': 'End day',
  'recording.dayContinued': 'Continuing the day you already started.',
  'segment.auto': 'New conversation (after a pause)',
  'segment.manual': 'New conversation',
  'segment.first': 'Conversation started',

  'gap.label': 'Not captured',
  'gap.ongoing': 'Not captured (ongoing)',
  'gap.reason.os_interruption': 'another app or a call used the microphone',
  'gap.reason.network_loss': 'the connection was lost',
  'gap.reason.permission_revoked': 'microphone access was turned off',
  'gap.reason.route_change': 'the audio device changed',
  'gap.reason.process_terminated': 'the app was closed by the system',
  'gap.reason.auth_expired': 'your sign-in expired',
  'gap.reason.provider_error': 'speech recognition failed',
  'gap.reason.unknown': 'unknown reason',

  'interruption.os_interruption': 'Another app or a call took the microphone.',
  'interruption.permission_revoked': 'Microphone access was turned off.',
  'interruption.route_change': 'The microphone changed.',
  'interruption.audio_focus_lost': 'Another app is using audio.',
  'interruption.process_terminated': 'The app was closed by the system.',
  'interruption.auth_expired':
    'Your sign-in expired. Sign in again to continue.',
  'interruption.stream_expired':
    'The connection was lost for too long. A gap is shown.',
  'interruption.stream_ended': 'This recording was ended from another device.',
  'interruption.stream_already_active':
    'Another recording is already active on your account.',
  'interruption.network_loss': 'The connection was lost.',
  'interruption.consent_required':
    'Recording did not start. Please read and accept the current notices first.',
  'interruption.unknown': 'Recording was interrupted.',

  'warning.provider_error':
    'Speech recognition had a problem. Some speech may be missing.',
  'warning.provider_unavailable':
    'Speech recognition is unavailable right now.',
  'warning.generic': 'There is a problem with captions.',
  'recording.gapOpen':
    'Audio is not reaching Inai right now. Speech during this time is missing and is marked as a gap.',
  'warning.consent_required':
    'Please read and accept the current notices before recording.',
  'warning.stop_not_confirmed':
    'Stopping could not be confirmed with the server. The recording ends there shortly.',

  'history.title': 'History',
  'history.empty': 'No conversations yet.',
  'history.day': 'Full day',
  'history.untitled': 'Conversation',
  'history.messages': '{count} messages',

  'detail.title': 'Conversation',
  'detail.edited': 'Edited',
  'detail.approxTime': 'approximate time',
  'detail.empty': 'No captions in this conversation.',
  'detail.loadMore': 'Load more',
  'detail.edit': 'Edit text',
  'detail.actionFor': '{action}: {text}',
  'detail.editLabel': 'Corrected text',
  'detail.save': 'Save',
  'detail.revert': 'Revert to original',
  'detail.original': 'Original: {text}',
  'detail.bookmark': 'Bookmark',
  'detail.unbookmark': 'Remove bookmark',
  'detail.bookmarked': 'Bookmarked',
  'detail.rename': 'Rename',
  'detail.renameLabel': 'Conversation name',
  'detail.notSynced': 'Saved on this device, not yet synced',
  'detail.conflictTitle': 'This text was changed on another device.',
  'detail.conflictTheirs': 'Other version: {text}',
  'detail.conflictMine': 'Your version: {text}',
  'detail.conflictTitleRename': 'This name was changed on another device.',
  'detail.rejected': 'The server did not accept this change.',
  'detail.keepMine': 'Keep my version',
  'detail.useTheirs': 'Use the other version',
  'detail.originalOnly': '(original text)',
  'detail.readOnly':
    'Editing needs the offline store, which is not available on this device.',
  'history.search': 'Search transcripts',
  'history.searchResults': '{count} results',
  'history.noResults': 'No matching captions.',
  'history.refresh': 'Refresh',
  'history.syncOffline': 'Offline. Showing transcripts saved on this device.',
  'history.syncFailed':
    'Could not sync. Showing transcripts saved on this device.',
  'history.storeUnavailable':
    'Offline copies are not available on this device. History needs a connection.',
  'history.storeReset':
    'Saved transcripts on this device could not be read and were removed. They are downloading again.',
  'history.conflicts':
    'Some edits need your decision. Open the conversation to choose.',
  'settings.signOutUnsyncedTitle': 'Unsynced edits',
  'settings.signOutUnsynced':
    '{count} edits on this device are not on the server yet. Signing out deletes them.',
  'settings.signOutAnyway': 'Sign out and delete',

  'settings.title': 'Settings',
  'settings.captionSize': 'Caption size',
  'settings.captionSizeValue': '{percent} percent',
  'settings.smaller': 'Smaller captions',
  'settings.larger': 'Larger captions',
  'settings.highContrast': 'High contrast',
  'settings.announceFinals': 'Read new captions aloud with the screen reader',
  'settings.hideInSwitcher': 'Hide transcripts in the app switcher',
  'settings.language': 'Recording language',
  'settings.noLanguage': 'No verified language available',
  'settings.signOut': 'Sign out',
  'settings.signOutFailed':
    'Signed out, but the transcripts saved on this device could not be deleted. Try signing in and out again.',
  'settings.stopRecordingFirst':
    'Stop the recording before signing out or deleting your account.',
  'settings.hideInSwitcherUnavailable':
    'Hiding transcripts in the app switcher is not available on this device yet.',
  'settings.deleteAccount': 'Delete account',
  'settings.deleteAccountHint':
    'Permanently deletes your account and all transcripts',
  'settings.deleteTitle': 'Delete your account?',
  'settings.deleteBody':
    'This permanently deletes your account and all your transcripts, on our servers and on this device. It cannot be undone. Export anything you want to keep first.',
  'settings.deleteConfirm': 'Delete everything',
  'settings.deleteIncomplete':
    'Your transcripts were deleted, but the sign-in account could not be removed yet. Try Delete account again.',
  'settings.deleteFailed':
    'Your account could not be deleted. Nothing was removed. Check your connection and try again.',
  'settings.deleting': 'Deleting your account',
  'settings.selected': 'Selected',
} as const;

export type StringKey = keyof typeof en;

const bundles: Record<string, Record<StringKey, string>> = { en };
let active: Record<StringKey, string> = en;

export function setLocale(locale: string): void {
  active = bundles[locale] ?? en;
}

export function t(
  key: StringKey,
  params?: Record<string, string | number>,
): string {
  let value: string = active[key] ?? en[key];
  if (params) {
    for (const [name, replacement] of Object.entries(params)) {
      value = value.split(`{${name}}`).join(String(replacement));
    }
  }
  return value;
}

/** Lookup for computed keys (for example `gap.reason.${reason}`) with a safe fallback. */
export function tDynamic(key: string, fallback: StringKey): string {
  return key in active ? active[key as StringKey] : t(fallback);
}
