/** Onboarding, sign-in and consent (journey: install, onboarding, sign in, consent). */

import React, { useState } from 'react';

import { t } from '../i18n/strings';
import { useApp } from '../state/AppContext';
import { Banner, Body, Button, Heading, Screen } from '../ui/components';

export function OnboardingScreen(): React.JSX.Element {
  const { update } = useApp();
  return (
    <Screen testID="screen-onboarding">
      <Heading>{t('onboarding.title')}</Heading>
      <Body>{t('onboarding.body1')}</Body>
      <Body>{t('onboarding.body2')}</Body>
      <Body>{t('onboarding.body3')}</Body>
      <Button
        label={t('common.continue')}
        onPress={() => update({ onboarded: true })}
        testID="onboarding-continue"
      />
    </Screen>
  );
}

export function SignInScreen(): React.JSX.Element {
  const { services, update } = useApp();
  return (
    <Screen testID="screen-signin">
      <Heading>{t('signin.title')}</Heading>
      <Body muted>{t('app.promise')}</Body>
      {services.auth.configured ? null : (
        <Banner message={t('signin.unconfigured')} />
      )}
      <Button
        label={t('signin.button')}
        onPress={() => undefined}
        disabled={!services.auth.configured}
      />
      {__DEV__ && !services.auth.configured ? (
        <Button
          label="Developer preview without an account"
          hint="Development builds only. Recording and history stay unavailable."
          kind="secondary"
          onPress={() => update({ previewWithoutAccount: true })}
          testID="dev-preview"
        />
      ) : null}
    </Screen>
  );
}

export function ConsentScreen(): React.JSX.Element {
  const { update, auth, consent, acceptConsent, refreshConsent } = useApp();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const signedIn = auth.status === 'signed_in';
  const accept = async () => {
    if (!signedIn) {
      // Development preview without an account: nothing to record on a server.
      update({ consentAccepted: true });
      return;
    }
    setBusy(true);
    setFailed(false);
    try {
      await acceptConsent();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Screen testID="screen-consent">
      <Heading>{t('consent.title')}</Heading>
      <Body>{t('consent.privacy')}</Body>
      <Body>{t('consent.bystanders')}</Body>
      {consent.status === 'error' ? (
        <>
          <Banner message={t('consent.checkFailed')} testID="consent-error" />
          <Button
            label={t('common.retry')}
            kind="secondary"
            onPress={refreshConsent}
            testID="consent-retry"
          />
        </>
      ) : null}
      {failed ? (
        <Banner message={t('consent.saveFailed')} testID="consent-failed" />
      ) : null}
      <Button
        label={t('consent.accept')}
        onPress={() => void accept()}
        disabled={busy || (signedIn && consent.status !== 'required')}
        testID="consent-accept"
      />
    </Screen>
  );
}
