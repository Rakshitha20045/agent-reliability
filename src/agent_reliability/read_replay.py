"""Conservative repair for replayable, authorized read commands."""

from collections.abc import Mapping

from agent_reliability.execution import Run

_SCHEMA_ERRORS = {"invalid_argument_type", "unknown_argument", "missing_required_arg"}
_REPLAYABLE_ERRORS = {
    "timeout",
    "rate_limited",
    "service_unavailable",
    "invalid_schema",
    *_SCHEMA_ERRORS,
}


class ReadReplay:
    """Keep the submitted read arguments separate from transformed observations."""

    def __init__(self, run: Run, *, episode_denial_recheck: bool = False):
        self.run = run
        self.episode_denial_recheck = episode_denial_recheck
        self.name: str | None = None
        self.arguments: dict = {}
        self.verified_arguments = False
        self.denial_rechecked = False

    def submitted(self, name: str, arguments: Mapping, *, contract_valid: bool) -> None:
        self.name = name
        self.arguments = dict(arguments)
        self.verified_arguments = contract_valid

    def eligible(self, code: str, *, steps_left: int, calls_left: int) -> bool:
        if (
            self.name is None
            or not self.verified_arguments
            or min(steps_left, calls_left) <= 0
            or self.run.remaining <= 0
        ):
            return False
        if code == "authz_denied":
            # An explicit one-event simulator recheck. No argument, token or tool changes.
            if not self.episode_denial_recheck or self.denial_rechecked:
                return False
            self.denial_rechecked = True
            return True
        return code in _REPLAYABLE_ERRORS
