from __future__ import annotations


class RetryLater(Exception):
    """Put the job back in the queue after `delay` seconds without counting it as a failure."""

    def __init__(self, message: str, *, delay: float = 30.0, requires: str | None = None):
        super().__init__(message)
        self.delay = delay
        self.requires = requires


class PermanentFailure(Exception):
    """The job cannot succeed by retrying; dead-letter it immediately."""
