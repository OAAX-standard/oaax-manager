"""The artifact index (shipped inside the package) and host platform detection."""

from __future__ import annotations

import json
import platform
import re
from urllib.parse import urlparse
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from ._enums import OS, Arch, Format, Kind, Vendor, coerce
from ._errors import OaaxError

ARCH_ALIASES = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}
OS_NAMES = {"linux": "linux", "windows": "windows", "darwin": "macos"}


NAME = re.compile(r"^[a-z0-9][a-z0-9._+-]*$")  # vendor, version, variant, arch: they become part of file names
SHA256 = re.compile(r"^[0-9a-f]{64}$")
VERSION = re.compile(r"^\d+(\.\d+)*$")  # releases only: orderable, no pre-release spellings
KEY_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
SUPPORTED_SCHEMA = 1  # the index format this version reads; a newer one asks the user to upgrade


class IndexLoadError(OaaxError):
    """The index file is unreadable, malformed, or written for a newer oaax-manager."""


@dataclass(frozen=True)
class Artifact:
    kind: str  # an open set: see enums.Kind for the known members; a newer index may hold others
    vendor: str
    version: str
    os: str  # linux | windows | macos | any, and whatever a newer index adds
    arch: str  # x86_64 | aarch64 | any, and whatever a newer index adds
    variant: str | None
    key: str
    size: int
    sha256: str
    url: str
    format: str | None = None  # how it is delivered (enums.Format); None: the default for its kind (a .tar.gz runtime)

    @property
    def filename(self) -> str:
        return self.key.rsplit("/", 1)[-1]

    def matches_host(self, host_os: str, host_arch: str) -> bool:
        return self.os in ("any", host_os) and self.arch in ("any", host_arch)


def host_platform() -> tuple[str, str]:
    """Return (os, arch) of this machine in index spelling; unknown values are passed through."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    return OS_NAMES.get(system, system), ARCH_ALIASES.get(machine, machine)


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def validate_entry(a: dict) -> None:
    """Reject anything that could escape the output directory or make a verification meaningless."""
    checks = [
        (bool(NAME.fullmatch(a["kind"])), "kind"),  # shapes only: the index, not this code, says which kinds, OSes and architectures exist
        (a["os"] == "any" or bool(NAME.fullmatch(a["os"])), "os"),
        (a.get("format") is None or bool(NAME.fullmatch(a["format"])), "format"),
        (a["arch"] == "any" or bool(NAME.fullmatch(a["arch"])), "arch"),
        (bool(NAME.fullmatch(a["vendor"])), "vendor"),
        (bool(VERSION.fullmatch(a["version"])), "version"),
        (a.get("variant") is None or bool(NAME.fullmatch(a["variant"])), "variant"),
        (type(a["size"]) is int and a["size"] > 0, "size"),
        (isinstance(a["sha256"], str) and bool(SHA256.fullmatch(a["sha256"])), "sha256"),
        (isinstance(a["key"], str) and all(KEY_PART.fullmatch(p) for p in a["key"].split("/")), "key"),
        (a["key"].rsplit("/", 1)[-1].split(".")[0].lower() not in WINDOWS_RESERVED, "key"),
    ]
    for ok, field in checks:
        if not ok:
            raise ValueError(f"invalid {field} in entry {a.get('key')!r}")


class Index(list):
    """The artifacts of an index, as a list of `Artifact` (it IS a list: iterate it, filter it, pass it as `index=`).
    More attributes may be added later; construct it with `load_index`."""

    schema: int = SUPPORTED_SCHEMA
    source: str | None = None  # the file it was read from; None for the packaged index


def load_index(source: str | Path | None = None, *, base_url: str | None = None) -> Index:
    """Load the packaged index (default) or the index file at `source`.

    `base_url` replaces the store address, for a mirror or a local test server such as `python -m http.server`:
    https, or http on localhost. A newer index format raises IndexLoadError asking for an upgrade; values this version
    does not know (a new kind, OS, architecture, format) are kept as plain strings.
    """
    try:
        if isinstance(source, str) and urlparse(source).scheme in ("http", "https"):
            raise ValueError("an index cannot be downloaded yet: give a file, or use base_url to point at another store")
        path = Path(source) if source else None
        text = path.read_text() if path else resources.files("oaax_manager").joinpath("index.json").read_text()
        data = json.loads(text)
        schema = data.get("schema", 1)
        if type(schema) is not int or schema > SUPPORTED_SCHEMA:
            raise ValueError(f"this index has format {schema!r} and needs a newer oaax-manager (this one reads format {SUPPORTED_SCHEMA}): "
                             "pip install --upgrade oaax-manager")
        base = (base_url or data["base_url"]).rstrip("/")
        parsed = urlparse(base)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")):
            raise ValueError(f"base_url must be https (http only for localhost): {base}")
        for a in data["artifacts"]:
            validate_entry(a)
        index = Index(
            Artifact(
                kind=coerce(Kind, a["kind"]), vendor=coerce(Vendor, a["vendor"]), version=a["version"],
                os=coerce(OS, a["os"]), arch=coerce(Arch, a["arch"]),  # known values are enum members, others stay strings
                variant=a.get("variant"), key=a["key"], size=a["size"], sha256=a["sha256"],
                url=f"{base}/{a['key']}", format=coerce(Format, a["format"]) if a.get("format") else None,
            )
            for a in data["artifacts"]
        )
        index.schema, index.source = schema, str(path) if path else None
        return index
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise IndexLoadError(f"cannot read the artifact index: {exc}") from exc
