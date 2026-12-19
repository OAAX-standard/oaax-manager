"""oaax-manager: list and fetch OAAX runtimes and toolchains, as a command line and as a Python library.

The public API is exactly the names in `__all__` (see `api.py` and the README); it follows semantic versioning.
"""

__version__ = "0.2.0"

from .api import ResolveError, artifacts, fetch, find, runtime_library, scan_machine  # noqa: E402  (after __version__: cli imports it)
from .download import FetchError  # noqa: E402
from .errors import OaaxError  # noqa: E402
from .index import Artifact, load_index  # noqa: E402
from .scan import Report  # noqa: E402

__all__ = [
    "Artifact", "FetchError", "OaaxError", "Report", "ResolveError", "__version__",
    "artifacts", "fetch", "find", "load_index", "runtime_library", "scan_machine",
]
