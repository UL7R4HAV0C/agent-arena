"""Arena exception types."""


class ArenaError(Exception):
    """Base class for all arena errors."""


class EgressBlocked(ArenaError):
    """An outbound request targeted a host that is not on the sandbox allowlist."""


class BudgetExceeded(ArenaError):
    """A scope (campaign or eval run) hit one of its LLM-call, token, conversation or time caps."""


class Killed(ArenaError):
    """The global kill switch is set; no further turns may be sent."""


class PromptPathError(ArenaError):
    """A prompt name resolved outside the prompts root, or the file does not exist."""
