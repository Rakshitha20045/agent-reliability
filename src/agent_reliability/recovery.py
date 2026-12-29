"""Verification and recovery use observable contracts without access to evaluation labels."""

from dataclasses import dataclass, field, replace
from enum import StrEnum
from math import ceil

from agent_reliability.contracts import Call, Count, Fingerprint, Intent, Page, Row
from agent_reliability.execution import Gateway, Stopped, ToolError
from agent_reliability.retail import PAGE_SIZE, fingerprint, matches
from agent_reliability.source_reference import Reference


class Policy(StrEnum):
    STANDARD = "B1"
    RETRY = "B2"
    DENSE = "B4"
    ADAPTIVE = "B5"

    @property
    def verifies(self) -> bool:
        return self in {self.DENSE, self.ADAPTIVE}


@dataclass
class Collection:
    tool: str
    rows: dict[int, Row] = field(default_factory=dict)
    cursor: int | None = None
    error: ToolError | None = None


@dataclass(frozen=True)
class Diagnosis:
    verdict: str
    cause: str
    evidence: Fingerprint | None = None
    confidence: str = "confirmed"
    expected_count: int | None = None


@dataclass(frozen=True)
class Strategy:
    name: str
    tool: str
    estimated_calls: int
    benefit: int


class Recovery:
    def __init__(
        self,
        gateway: Gateway,
        intent: Intent,
        policy: Policy,
        retry_limit: int = 1,
        *,
        reference: Reference | None = None,
    ):
        self.gateway = gateway
        self.intent = intent
        self.policy = policy
        self.retry_limit = retry_limit
        self.reference = reference
        self.reference_versions_checked = False
        self.reference_observations = {}
        self.evidence: dict[str, Count | Fingerprint] = {}
        self.tried: set[tuple[str, str]] = set()
        self.attempted_pages: set[str] = set()

    @property
    def run(self):
        return self.gateway.run

    def _call(self, tool, action, purpose, **kwargs):
        return self.gateway.call(self._request(tool, action, **kwargs), purpose)

    def _request(self, tool, action, **kwargs) -> Call:
        return Call(tool=tool, action=action, scope=self.intent.scope, **kwargs)

    def read(self, result: Collection, purpose: str) -> Collection:
        scope = self.intent.scope
        self.attempted_pages.add(result.tool)
        while True:
            observation = self._call(result.tool, "page", purpose, cursor=result.cursor)
            if observation.error:
                result.error = observation.error
                return result
            page: Page = observation.parsed
            ids = [row.row_id for row in page.rows]
            if page.next_cursor is not None and (
                not ids or page.next_cursor != ids[-1] or page.next_cursor <= (result.cursor or 0)
            ):
                result.error = ToolError("pagination_invalid")
                return result
            if self.policy.verifies:
                if len(ids) != len(set(ids)) or result.rows.keys() & set(ids):
                    result.error = ToolError("duplicate_ids")
                    return result
                if ids != sorted(ids) or (ids and ids[0] <= (result.cursor or 0)):
                    result.error = ToolError("pagination_invalid")
                    return result
                if any(not matches(scope, row) for row in page.rows):
                    result.error = ToolError("scope_mismatch")
                    return result
            result.rows.update((row.row_id, row) for row in page.rows)
            if len(result.rows) > self.run.limits.rows:
                raise Stopped("row_budget")
            result.cursor = page.next_cursor
            result.error = None
            if result.cursor is None:
                return result

    def _evidence(self, sources: tuple[str, ...], action: str):
        if action in self.evidence:
            return self.evidence[action]
        transient = None
        for source in sources:
            if not self.gateway.available(source, action):
                continue
            request = self._request(source, action)
            if self.gateway.blocked(request, "evidence") == "repeated_call":
                continue
            observation = self.gateway.call(request, "evidence")
            if observation.error is None:
                return self._remember(action, observation)
            if observation.error.retryable and transient is None:
                transient = observation
        if transient is not None and not self.gateway.blocked(transient.call, "evidence"):
            delay = transient.error.retry_after
            # Evidence recovery should not consume the remaining run on a long Retry-After.
            if max(0.10, delay) < min(1.0, self.run.remaining):
                self.run.backoff(0, delay)
                observation = self.gateway.call(transient.call, "evidence")
                if observation.error is None:
                    return self._remember(action, observation)
        return None

    def _remember(self, action, observation):
        self.evidence[action] = observation.parsed
        self.run.event(
            "evidence_accepted",
            action=action,
            source=observation.call.tool,
            tool_event_seq=len(self.run.events),
            cached_for_snapshot=True,
        )
        return observation.parsed

    def _source_observation(self, tool: str, action: str):
        key = (tool, action)
        if key not in self.reference_observations:
            if not self.gateway.available(tool, action):
                return None
            observation = self._call(tool, action, "evidence")
            if observation.error is None:
                self.reference_observations[key] = observation.parsed
        return self.reference_observations.get(key)

    def _verify_source(self, result: Collection) -> Diagnosis:
        reference = self.reference
        scope = self.intent.scope
        expected = reference.expected(scope)
        if expected is None:
            return Diagnosis("unverified", "source_scope_unsupported", confidence="unknown")
        paths = ("sql", "rest")
        if not self.reference_versions_checked:
            versions = {tool: self._source_observation(tool, "snapshot") for tool in paths}
            if any(
                v is not None and v.sha256 != reference.archive_sha256 for v in versions.values()
            ):
                return Diagnosis("unverified", "dataset_version_mismatch")
            if any(v is None for v in versions.values()):
                return Diagnosis("unverified", "dataset_version_unavailable", confidence="unknown")
            self.reference_versions_checked = True

        rows = [result.rows[key] for key in sorted(result.rows)]
        observed = fingerprint(rows)
        self.run.require_time()
        groups = reference.grouped_deltas(scope, rows)
        count = self._source_observation("sql", "count")
        proofs = {tool: self._source_observation(tool, "fingerprint") for tool in paths}

        def same(left, right):
            return left is not None and (left.count, left.identity_digest, left.digest) == (
                right.count,
                right.identity_digest,
                right.digest,
            )

        sources_match = {tool: same(proof, expected) for tool, proof in proofs.items()}
        rows_match = same(observed, expected) and not groups
        if observed.count < expected.count:
            difference = "missing_rows"
        elif observed.count > expected.count:
            difference = "unexpected_rows"
        elif observed.identity_digest != expected.identity_digest:
            difference = "identity_mismatch"
        elif observed.digest != expected.digest:
            difference = "content_discrepancy"
        else:
            difference = "group_count_mismatch" if groups else None
        self.run.event(
            "source_integrity",
            expected_count=expected.count,
            observed_count=observed.count,
            sql_count=count.count if count else None,
            grouped_deltas=groups,
            difference=difference,
            missing_ids=(
                len(set(expected.ids) - result.rows.keys()) if expected.ids is not None else None
            ),
            unexpected_ids=(
                len(result.rows.keys() - set(expected.ids)) if expected.ids is not None else None
            ),
            source_matches=sources_match,
            evidence_available={tool: proof is not None for tool, proof in proofs.items()},
        )

        if count is None or any(
            proof is None or proof.identity_digest is None for proof in proofs.values()
        ):
            return Diagnosis("unverified", "source_evidence_unavailable", confidence="unknown")
        if rows_match and all(sources_match.values()) and count.count == expected.count:
            return Diagnosis("verified", "source_integrity_agrees", expected)
        if rows_match and sources_match["sql"] and count.count == expected.count:
            return Diagnosis("verified", "source_integrity_agrees_rest_disagreement", expected)
        if rows_match:
            return Diagnosis("unverified", "source_retrieval_disagreement", confidence="unknown")
        if (
            all(same(proof, observed) for proof in proofs.values())
            and count.count == observed.count
        ):
            return Diagnosis(
                "unverified", "shared_snapshot_integrity_mismatch", confidence="suspected"
            )
        # Require a clean direct SQL proof before assigning a recoverable route discrepancy.
        if count.count == expected.count and sources_match["sql"]:
            self.run.event(
                "integrity_attribution", cause="retrieval_path_mismatch", confidence="suspected"
            )
            return Diagnosis("incomplete", difference, expected, "suspected", expected.count)
        return Diagnosis("unverified", "source_retrieval_disagreement", confidence="unknown")

    def verify(self, result: Collection, sources: tuple[str, ...]) -> Diagnosis:
        if result.error:
            return Diagnosis(
                "invalid",
                result.error.code,
                confidence="suspected" if result.error.retryable else "confirmed",
            )
        if self.reference is not None:
            return self._verify_source(result)
        needs_content = self.intent.operation != "count" and bool(result.rows)
        dense = self.policy == Policy.DENSE
        # A zero count and an empty page can share an omission. Require a second
        # evidence operation before asserting that the scoped collection is empty.
        corroborate = dense or not result.rows
        count = self._evidence(sources, "count") if corroborate or not needs_content else None
        proof = self._evidence(sources, "fingerprint") if corroborate or needs_content else None
        if count and proof and count.count != proof.count:
            return Diagnosis("unverified", "evidence_conflict")
        if (corroborate and (count is None or proof is None)) or (
            proof is None if needs_content else count is None
        ):
            return Diagnosis("unverified", "evidence_unavailable", confidence="unknown")
        authoritative = proof or count
        if len(result.rows) != authoritative.count:
            return Diagnosis(
                "incomplete",
                "missing_rows" if len(result.rows) < authoritative.count else "unexpected_rows",
                proof,
                expected_count=authoritative.count,
            )
        if proof:
            observed = fingerprint(result.rows[key] for key in sorted(result.rows))
            if observed.digest != proof.digest:
                return Diagnosis("invalid", "content_discrepancy", proof)
        return Diagnosis("verified", "scoped_evidence_agrees", proof)

    def plan(
        self, result: Collection, diagnosis: Diagnosis, alternatives: tuple[str, ...]
    ) -> list[Strategy]:
        if diagnosis.verdict == "unverified":
            return []
        proposed = []
        if result.error and result.error.retryable:
            request = self._request(result.tool, "page", cursor=result.cursor)
            delay = max(0.10, result.error.retry_after)
            proposed.append((Strategy("retry", result.tool, 1, 10), request, delay))
        proof = diagnosis.evidence
        if proof is not None and proof.ids is not None and result.rows:
            missing = tuple(sorted(set(proof.ids) - result.rows.keys()))
            if missing:
                for tool in alternatives:
                    request = self._request(tool, "ids", ids=missing)
                    proposed.append((Strategy("targeted", tool, 1, 12), request, 0))
        if result.rows and result.error is None and diagnosis.cause == "missing_rows":
            request = self._request(result.tool, "page", cursor=max(result.rows))
            gap = diagnosis.expected_count - len(result.rows)
            proposed.append(
                (Strategy("continue", result.tool, max(1, ceil(gap / PAGE_SIZE)), 10), request, 0)
            )
        estimate = max(1, ceil((diagnosis.expected_count or len(result.rows)) / PAGE_SIZE))
        for tool in alternatives:
            if tool not in self.attempted_pages:
                request = self._request(tool, "page")
                proposed.append((Strategy("fallback", tool, estimate, 9), request, 0))

        eligible = []
        budget_stop = None
        for option, request, delay in proposed:
            if (option.name, option.tool) in self.tried:
                continue
            reason = self.gateway.blocked(request, "recovery")
            if reason is None and delay >= self.run.remaining:
                reason = "retry_after_exceeds_wall_time"
            if reason:
                if reason in {"wall_time", "tool_calls", "recovery_calls"}:
                    budget_stop = reason
                self.run.event(
                    "strategy_skipped", strategy=option.name, tool=option.tool, reason=reason
                )
                continue
            eligible.append(option)
        if not eligible and budget_stop:
            raise Stopped(budget_stop)
        return sorted(eligible, key=lambda option: option.estimated_calls - option.benefit)

    def apply(self, strategy: Strategy, result: Collection, diagnosis: Diagnosis) -> Collection:
        if strategy.name == "retry":
            self.run.backoff(0, result.error.retry_after)
            return self.read(replace(result, rows=dict(result.rows)), "recovery")
        if strategy.name == "continue":
            return self.read(
                replace(result, rows=dict(result.rows), cursor=max(result.rows)), "recovery"
            )
        if strategy.name == "targeted":
            ids = set(diagnosis.evidence.ids)
            requested = tuple(sorted(ids - result.rows.keys()))
            observation = self._call(strategy.tool, "ids", "recovery", ids=requested)
            if observation.error:
                return replace(result, error=observation.error)
            page = observation.parsed
            if page.next_cursor is not None or {r.row_id for r in page.rows} != set(requested):
                return replace(result, error=ToolError("targeted_ids_mismatch"))
            reconciled = {key: row for key, row in result.rows.items() if key in ids}
            reconciled.update((row.row_id, row) for row in page.rows)
            if any(not matches(self.intent.scope, row) for row in reconciled.values()):
                return replace(result, error=ToolError("scope_mismatch"))
            return Collection(result.tool, reconciled)
        return self.read(Collection(strategy.tool), "recovery")

    def retrieve(self, primary: str) -> tuple[Collection, Diagnosis, bool]:
        alternatives = tuple(tool for tool in self.gateway.registry if tool != primary)
        result = self.read(Collection(primary), "retrieve")
        if not self.policy.verifies:
            for attempt in range(self.retry_limit if self.policy == Policy.RETRY else 0):
                if not result.error or not result.error.retryable:
                    break
                self.run.backoff(attempt, result.error.retry_after)
                result = self.read(result, "recovery")
            return (
                result,
                Diagnosis("invalid", result.error.code)
                if result.error
                else Diagnosis("unchecked", "baseline"),
                False,
            )

        recovered = False
        initial_rows = len(result.rows)
        while True:
            self.run.transition("verification")
            diagnosis = self.verify(result, alternatives)
            self.run.event(
                "diagnosis",
                verdict=diagnosis.verdict,
                cause=diagnosis.cause,
                confidence=diagnosis.confidence,
                rows=len(result.rows),
                observed_tool=result.tool,
            )
            if diagnosis.verdict == "verified":
                if recovered:
                    self.run.event(
                        "reconciled", before_rows=initial_rows, after_rows=len(result.rows)
                    )
                return result, diagnosis, recovered
            self.run.transition("recovery_planning")
            options = self.plan(result, diagnosis, alternatives)
            pick = options[0] if options else None
            self.run.event(
                "plan",
                candidates=[strategy.name for strategy in options],
                selected=pick.name if pick else None,
                strategies=[
                    {
                        "name": option.name,
                        "tool": option.tool,
                        "estimated_calls": option.estimated_calls,
                        "benefit": option.benefit,
                    }
                    for option in options
                ],
            )
            if pick is None:
                return result, diagnosis, False
            self.tried.add((pick.name, pick.tool))
            recovered = True
            try:
                result = self.apply(pick, result, diagnosis)
            except Stopped as exc:
                if str(exc) not in {"repeated_call", "retry_after_exceeds_wall_time"}:
                    raise
                self.run.event("strategy_blocked", strategy=pick.name, reason=str(exc))
