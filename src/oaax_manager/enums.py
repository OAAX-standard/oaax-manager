"""Names for the values that appear in the index, so code does not spell them as bare strings.

Every enum is a `str` subclass: `Kind.RUNTIME == "runtime"`, it can be used as a dict key, in JSON and in f-strings, and every
function of the library also accepts the plain string. The index is open: a newer index may hold a kind, OS, architecture or
format that this version has no member for. Such values stay plain strings (`artifact.kind` is a `str`), so adding a member
later is an addition, never a break.
"""

from __future__ import annotations

from enum import Enum


class _Name(str, Enum):
    def __str__(self) -> str:
        return self.value

    __hash__ = str.__hash__  # Enum hashes the member name: without this {"runtime": 1}[Kind.RUNTIME] would raise KeyError


class Kind(_Name):
    RUNTIME = "runtime"  # the OAAX runtime library of a chip
    TOOLCHAIN = "toolchain"  # converts an ONNX model for a chip; see Format for how it is delivered


class Format(_Name):
    DOCKER_TAR = "docker-tar"  # `docker load -i`
    WHEEL = "wheel"  # `uv tool install`


class OS(_Name):
    LINUX = "linux"
    WINDOWS = "windows"
    MACOS = "macos"


class Arch(_Name):
    X86_64 = "x86_64"
    AARCH64 = "aarch64"


AUTO = "auto"  # variant="auto": the build `scan` recommends for this machine


def plain(value):
    """An enum member or a string, as the string the index uses; None and unknown strings pass through."""
    return value.value if isinstance(value, Enum) else value
