import type { RecordingMode } from '../native/engineTypes';

export type RootStackParamList = {
  Onboarding: undefined;
  SignIn: undefined;
  Consent: undefined;
  Home: undefined;
  Recording: { mode: RecordingMode };
  History: undefined;
  ConversationDetail: {
    conversationId: string;
    title?: string;
    timezone?: string;
  };
  Settings: undefined;
};
