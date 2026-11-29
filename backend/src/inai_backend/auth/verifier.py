"""Firebase ID-token verification and account directory (T1.3, T7.4).

``TokenVerifier`` is the seam used by REST and WebSocket authentication. Production uses
``FirebaseTokenVerifier`` (Firebase Admin SDK: signature, issuer, audience, expiry and subject are
checked by ``verify_id_token``). Tests inject a test double; there is no bypass in production code.
For local development without real Firebase, the Admin SDK honours the Authentication emulator
through ``FIREBASE_AUTH_EMULATOR_HOST``.

Revocation: ``check_revoked=True`` additionally asks Firebase whether the user was disabled,
deleted or had their tokens revoked. It costs a network call, so it is used where a session is
long-lived or the operation is destructive (WebSocket ``stream.auth``/``stream.reauth`` and
account deletion), not on every REST read. Deleted accounts are also refused locally by the
deleted-account guard (``auth.users``), which needs no network call.

Tokens are never logged, and verification errors never include the token.
"""

import datetime as dt
from dataclasses import dataclass
from typing import Any, Protocol

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions


@dataclass(frozen=True)
class VerifiedPrincipal:
    subject: str
    expires_at: dt.datetime


class InvalidToken(Exception):
    """The token is missing, malformed, expired, revoked or for another audience."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class VerifierUnavailable(Exception):
    """Verification could not be completed (for example Firebase unreachable). Not a bad token."""


class TokenVerifier(Protocol):
    def verify(self, id_token: str, *, check_revoked: bool = False) -> VerifiedPrincipal: ...


class AccountDirectory(Protocol):
    """Identity-provider account operations (Firebase Authentication users)."""

    def delete_user(self, subject: str) -> None:
        """Delete the auth user. Succeeds if the user no longer exists. Raises
        ``VerifierUnavailable`` if the provider cannot be reached."""
        ...


def principal_from_claims(claims: dict[str, Any]) -> VerifiedPrincipal:
    subject = claims.get("sub") or claims.get("uid")
    exp = claims.get("exp")
    if not isinstance(subject, str) or not subject:
        raise InvalidToken("missing_subject")
    if not isinstance(exp, int | float):
        raise InvalidToken("missing_expiry")
    return VerifiedPrincipal(subject=subject, expires_at=dt.datetime.fromtimestamp(exp, dt.UTC))


def _app(project_id: str, app_name: str) -> firebase_admin.App:
    try:
        return firebase_admin.get_app(app_name)
    except ValueError:
        return firebase_admin.initialize_app(options={"projectId": project_id}, name=app_name)


class FirebaseTokenVerifier:
    """Verifies Firebase ID tokens for one Firebase project."""

    def __init__(self, project_id: str, app_name: str = "inai-auth") -> None:
        self._app = _app(project_id, app_name)

    def verify(self, id_token: str, *, check_revoked: bool = False) -> VerifiedPrincipal:
        if not id_token:
            raise InvalidToken("missing")
        try:
            claims = firebase_auth.verify_id_token(
                id_token, app=self._app, check_revoked=check_revoked
            )
        except firebase_auth.ExpiredIdTokenError as exc:
            raise InvalidToken("expired") from exc
        except firebase_auth.RevokedIdTokenError as exc:
            raise InvalidToken("revoked") from exc
        except firebase_auth.UserDisabledError as exc:
            raise InvalidToken("disabled") from exc
        except firebase_auth.CertificateFetchError as exc:
            raise VerifierUnavailable("certificates") from exc
        except firebase_auth.UserNotFoundError as exc:
            raise InvalidToken("user_deleted") from exc
        except (firebase_auth.InvalidIdTokenError, ValueError) as exc:
            raise InvalidToken("invalid") from exc
        except firebase_exceptions.FirebaseError as exc:
            # Revocation lookups that fail for transport reasons are not a verdict on the token.
            raise VerifierUnavailable("firebase") from exc
        return principal_from_claims(claims)


class FirebaseAccountDirectory:
    """Deletes Firebase Authentication users (requires Admin credentials on the server)."""

    def __init__(self, project_id: str, app_name: str = "inai-auth") -> None:
        self._app = _app(project_id, app_name)

    def delete_user(self, subject: str) -> None:
        try:
            firebase_auth.delete_user(subject, app=self._app)
        except firebase_auth.UserNotFoundError:
            return
        except firebase_exceptions.FirebaseError as exc:
            raise VerifierUnavailable("firebase") from exc
