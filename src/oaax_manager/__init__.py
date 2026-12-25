"""oaax-manager: list and fetch OAAX runtimes and toolchains, as a command line and as a Python library.

The public API is exactly the names in `__all__` (see `api.py` and the README); it follows semantic versioning.
"""

__version__ = "0.2.0"

from .api import Fetched, ResolveError, download, fetch, list_artifacts, resolve, scan  # noqa: E402  (after __version__: cli imports it)
from ._download import FetchError  # noqa: E402
from .enums import OS, Arch, Format, Kind, Variant, Vendor  # noqa: E402
from .errors import OaaxError  # noqa: E402
from .index import Artifact, Index, IndexLoadError, load_index  # noqa: E402
from ._scan import Check, Chip, Report, Runtime  # noqa: E402

__all__ = [
    "OS", "Arch", "Artifact", "Check", "Chip", "FetchError", "Fetched", "Format", "Index", "IndexLoadError", "Kind", "OaaxError",
    "Report", "ResolveError", "Runtime", "Variant", "Vendor", "__version__", "download", "fetch", "list_artifacts", "load_index", "resolve", "scan",
]
