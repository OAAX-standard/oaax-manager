"""One base class for every error oaax-manager raises on purpose: library users catch `OaaxError`."""


class OaaxError(Exception):
    """A request that cannot be done (unknown artifact, failed download, unreadable index, unsupported OS)."""
