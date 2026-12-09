"""The connection to RAMIS, isolated behind one small interface so an IRD
specification change only ever touches this file."""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class SubmissionResult:
    accepted: bool
    reference: str | None = None     # RAMIS's acknowledgement number, when accepted
    error_code: str | None = None
    message: str = ""
    retryable: bool = False          # True for network/server problems, False for a rejected document


class RamisAdapter(ABC):
    """Everything SmartGrocer needs from RAMIS. A real implementation maps the
    neutral `document` dict (see queue.build_document) to the official payload."""

    @abstractmethod
    def submit(self, document: dict) -> SubmissionResult:
        ...

    @abstractmethod
    def status(self, reference: str) -> SubmissionResult:
        ...


class MockRamisAdapter(RamisAdapter):
    """In-memory stand-in for tests and demos. Accepts documents, rejects ones
    without a supplier TIN, and can be told to fail like a network outage."""

    def __init__(self, offline: bool = False):
        self.offline = offline
        self.received: dict[str, dict] = {}

    def submit(self, document: dict) -> SubmissionResult:
        if self.offline:
            return SubmissionResult(False, error_code="NETWORK", message="RAMIS not reachable", retryable=True)
        if not document.get("supplier", {}).get("tin"):
            return SubmissionResult(False, error_code="MISSING_TIN", message="Supplier TIN is required")
        if document["document_uuid"] in self.received:  # idempotent, like a real e-invoicing API should be
            return SubmissionResult(True, reference=self.received[document["document_uuid"]]["_ref"])
        ref = "MOCK-" + uuid.uuid4().hex[:10].upper()
        self.received[document["document_uuid"]] = {**document, "_ref": ref}
        return SubmissionResult(True, reference=ref)

    def status(self, reference: str) -> SubmissionResult:
        ok = any(d["_ref"] == reference for d in self.received.values())
        return SubmissionResult(ok, reference=reference if ok else None)


class IrdWebApiAdapter(RamisAdapter):
    """Placeholder for the real IRD RAMIS Web API connection.

    Deliberately not implemented: the endpoints, authentication (the IRD
    refers to JWT-based access), payload fields and error codes must come
    from the IRD's official integration specification after onboarding.
    Credentials will be read from Windows Credential Manager on the Main
    Till only - never stored in files or in this code."""

    def __init__(self, *_, **__):
        raise NotImplementedError(
            "The IRD RAMIS Web API connection needs the official IRD integration specification "
            "(contact ramis.webapi@ird.gov.lk). Until then use MockRamisAdapter for testing."
        )

    def submit(self, document: dict) -> SubmissionResult:  # pragma: no cover
        raise NotImplementedError

    def status(self, reference: str) -> SubmissionResult:  # pragma: no cover
        raise NotImplementedError
