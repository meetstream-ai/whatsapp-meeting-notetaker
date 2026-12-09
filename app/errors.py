"""Two kinds of failure: worth retrying, or not."""


class TemporaryError(Exception):
    """A step failed but may work later (network, rate limit, server error)."""


class PermanentError(Exception):
    """A step can never succeed as it is. The message is shown to the user."""
