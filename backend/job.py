"""Wire identity is independent of document.original_blob_sha256 (edits change bytes)."""

from hashlib import file_digest, sha256
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

RESULTS = {
    "compile": "docx",
    "verify_word": "verification",
    "grid": "grid",
    "layout": "paragraphs",
    "link": "docx",
    "compare": "differences",
    "stage": "ranges",
    "verify_book": "lineage",
    "inspect_book": "unit",
    "scope": "cells",
    "snapshot": "cells",
    "preview": "calculation",
    "pdf_check": "digest",
    "probe": "capabilities",
    "index": "index", "render": "rasters", "index_or_render": "index_or_render",
    "distribution": "pdf",
    "pdf": "pdf", "docx": "docx", "workbook": "xlsx",
}
INPUTS = {"input", "document", "operation", "transcripts", "candidate"}
MAX_INPUT = 100 << 20


def fingerprint(root):
    """Commit to the complete flat response, including artifacts and reports."""
    from backend.frames import OUTPUT

    digest = sha256()
    for path in sorted(root.iterdir()):
        if path.name == "receipt" or not OUTPUT.fullmatch(path.name):
            continue
        digest.update(path.name.encode("ascii") + b"\0")
        with path.open("rb") as stream:
            digest.update(file_digest(stream, "sha256").digest())
    return digest.hexdigest()


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nonce: UUID = Field(default_factory=uuid4)
    matter: UUID
    document: UUID
    version: UUID
    action: str = Field(max_length=32)
    expected: str = Field(max_length=32)
    digests: dict[str, str] = Field(max_length=len(INPUTS))

    @classmethod
    def pin(cls, root, doc, action):
        if action not in RESULTS:
            raise ValueError("Unsupported processor action")
        digests = {}
        for name in INPUTS:
            path = root / name
            if not path.exists():
                continue
            if path.stat().st_size > MAX_INPUT:
                raise ValueError("Processor input too large")
            digests[name] = sha256(path.read_bytes()).hexdigest()
        return cls(
            matter=doc.matter_id, document=doc.id, version=doc.head_version_id,
            action=action, expected=RESULTS[action], digests=digests,
        )

    def validate_input(self, root, doc, action):
        actual = Job.pin(root, doc, action)
        if actual.model_copy(update={"nonce": self.nonce}) != self:
            raise ValueError("Processor input mismatch")

    def accept(self, raw, root):
        receipt = Receipt.model_validate_json(raw)
        if receipt.job == self and receipt.error == "unsupported":
            raise UnsupportedPDF()
        if receipt.job != self or receipt.error or receipt.digest != fingerprint(root):
            raise ValueError("Processor result mismatch or invalid input")


class UnsupportedPDF(ValueError):
    pass


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    job: Job
    digest: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    error: Literal["invalid", "unsupported", "budget"] | None = None
