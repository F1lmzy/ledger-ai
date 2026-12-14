"""Adapter from gated proposals to versioned writes owned by the workflow runner."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool

from packages.contracts import tools as t
from packages.contracts.protocols import ExcelEngine, WordRedlineEngine


@dataclass
class EngineCommit:
    # publish checks the expected HEAD and edit idempotency in one transaction.
    read_head: Callable[[], Awaitable[bytes]]
    publish: Callable[[bytes, bytes, t.StrictToolModel, str], Awaitable[t.GateDecision]]
    word: WordRedlineEngine | None = None
    excel: ExcelEngine | None = None
    attach_comment: Callable | None = None

    async def __call__(self, proposal, comment):
        before = await self.read_head()
        if isinstance(proposal, t.ProposeExcelInputInput):
            if self.excel is None:
                raise RuntimeError("Excel engine not configured")
            after, gate = await run_in_threadpool(
                self.excel.patch_and_recalc, before, proposal
            )
        else:
            after, gate = await run_in_threadpool(
                self.patch_word, before, proposal, comment
            )
        if not gate.allowed:
            return gate
        return await self.publish(before, after, proposal, comment)

    def patch_word(self, before, proposal, comment):
        if self.word is None:
            raise RuntimeError("Word engine not configured")
        if isinstance(proposal, t.FlagOpenItemInput):
            if self.attach_comment is None:
                raise RuntimeError("Comment-only adapter not configured")
            after, gate = self.attach_comment(before, proposal, comment)
        else:
            cascade = self.word.analyze_cascade(
                before,
                source_anchor_id=proposal.anchor_id,
                removed_text=proposal.expected_substring,
            )
            if cascade and (cascade.orphaned_terms or cascade.broken_section_refs):
                return before, t.GateDecision(
                    allowed=False,
                    error_code="CASCADE_WARNING",
                    message="Review downstream references",
                    details=cascade.model_dump(mode="json"),
                )
            after, gate = self.word.apply_redline(
                before, proposal, comment_text=comment
            )
        if not gate.allowed:
            return before, gate
        check = self.word.verify_roundtrip(before, after)
        if not (
            check.passed
            and check.prior_revisions_intact
            and check.untouched_zip_hashes_match
        ):
            return before, t.GateDecision(
                allowed=False,
                error_code="PROTECTED_REVISION",
                message="Roundtrip verification failed",
            )
        return after, gate
