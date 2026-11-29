"""Verified-language catalog (T1.4, design.md section 5).

A versioned, schema-validated JSON file changed only through reviewed commits. The shipped
catalog is empty: no language is verified until T0.2 evidence exists. A verified entry must carry
its provider locale, evidence reference and verification date, otherwise the file is rejected.
"""

import datetime as dt
import json
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AppCode = Literal["ta", "te", "kn", "ml", "hi", "en"]


class LanguageStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED_STREAMING = "verified_streaming"
    VERIFIED_LIMITED = "verified_limited"
    UNSUPPORTED = "unsupported"


VERIFIED = {LanguageStatus.VERIFIED_STREAMING, LanguageStatus.VERIFIED_LIMITED}


class LanguageEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    app_code: AppCode
    display_name_native: str = Field(min_length=1)
    display_name_en: str = Field(min_length=1)
    provider_id: str = Field(min_length=1)
    provider_locale: str = ""
    status: LanguageStatus
    evidence_ref: str = ""
    verified_at: dt.date | None = None
    region: str | None = None
    limitations: str = ""

    @property
    def is_verified(self) -> bool:
        return self.status in VERIFIED

    @model_validator(mode="after")
    def _verified_needs_evidence(self) -> "LanguageEntry":
        if self.is_verified:
            missing = [
                name
                for name, value in (
                    ("provider_locale", self.provider_locale),
                    ("evidence_ref", self.evidence_ref),
                    ("verified_at", self.verified_at),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"verified entry {self.app_code} lacks {', '.join(missing)}")
        if self.status is LanguageStatus.VERIFIED_LIMITED and not self.limitations:
            raise ValueError(f"verified_limited entry {self.app_code} must state limitations")
        return self


class CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    languages: list[LanguageEntry]

    @model_validator(mode="after")
    def _unique(self) -> "CatalogFile":
        keys = [(e.provider_id, e.app_code, e.region) for e in self.languages]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate (provider_id, app_code, region) entry")
        return self


class LanguageCatalog:
    def __init__(self, entries: list[LanguageEntry], provider_id: str, region: str | None) -> None:
        self._entries = entries
        self._provider_id = provider_id
        self._region = region

    @classmethod
    def load(cls, path: Path, provider_id: str, region: str | None) -> "LanguageCatalog":
        parsed = CatalogFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        return cls(parsed.languages, provider_id, region)

    def verified(self) -> list[LanguageEntry]:
        """Entries offered to users: verified, for the active provider and region."""
        return [
            e
            for e in self._entries
            if e.is_verified
            and e.provider_id == self._provider_id
            and (self._region is None or e.region in (None, self._region))
        ]

    def find_verified(self, app_code: str) -> LanguageEntry | None:
        return next((e for e in self.verified() if e.app_code == app_code), None)
