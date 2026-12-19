"""The public Python API: everything the command line does, as functions that return values and print nothing.

    from oaax_manager import find, fetch, runtime_library, scan_machine

    report = scan_machine()                              # which accelerators are here, which runtime fits
    artifact = find("runtime", "intel")                  # one index entry; raises ResolveError if it is ambiguous
    path = fetch(artifact, "downloads")                  # verified download (runtimes are extracted); returns the path
    library = runtime_library(path)                      # libRuntimeLibrary.so / RuntimeLibrary.dll

The names listed in `oaax_manager.__all__` follow semantic versioning. The CLI (`cli.py`) is a thin layer over this module.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Callable, Optional

from .download import (
    FetchError, check_disk_space, download, fetch_lock, part_bytes, safe_extract, sha256_file, show_progress, verify_extracted,
)
from .errors import OaaxError
from .index import Artifact, host_platform, load_index, version_key
from .scan import Report, scan
from .system import System

Log = Optional[Callable[[str], None]]  # receives human-readable progress lines; None keeps fetch() silent (no progress bar either)
RUNTIME_LIBRARIES = ("libRuntimeLibrary.so", "RuntimeLibrary.dll")


class ResolveError(OaaxError):
    """No artifact, or more than one, matches the request: the message says what to specify."""


def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    raise AssertionError


def describe(a: Artifact) -> str:
    parts = [a.kind, a.vendor, a.version]
    if a.variant:
        parts.append(a.variant)
    if a.kind == "runtime":
        parts.append(f"{a.os}-{a.arch}")
    return " ".join(parts)


def artifacts(index: list[Artifact] | None = None, *, kind: str | None = None, vendor: str | None = None) -> list[Artifact]:
    """The entries of the index (the packaged one by default), optionally of one kind and vendor, in a stable order."""
    rows = [a for a in (load_index() if index is None else index) if kind in (None, a.kind) and vendor in (None, a.vendor)]
    return sorted(rows, key=lambda a: (a.kind, a.vendor, a.os, a.arch, a.variant or "", version_key(a.version)))


def scan_machine(index: list[Artifact] | None = None) -> Report:
    """Which accelerators this machine has and whether an OAAX runtime can use them. Read-only; see `Report.to_dict()`."""
    return scan(System(), load_index() if index is None else index)


def find(kind: str, vendor: str, *, version: str | None = None, variant: str | None = None, os: str | None = None,
         arch: str | None = None, index: list[Artifact] | None = None) -> Artifact:
    """Pick exactly one artifact or explain what to specify; never guess between variants.

    `kind`: runtime | toolchain | wheel. Runtimes default to this machine's os and arch; the default version is the
    newest one that exists for the platform (and variant). `variant="auto"` takes the build `scan_machine()` recommends here.
    """
    index = load_index() if index is None else index
    if kind != "runtime" and (os or arch):
        raise ResolveError("--os/--arch only apply to runtimes (toolchains and wheels run on any OS)")
    candidates = [a for a in index if a.kind == kind and a.vendor == vendor]
    if not candidates:
        known = sorted({a.vendor for a in index if a.kind == kind})
        other = sorted({a.kind for a in index if a.vendor == vendor})
        if other:
            raise ResolveError(f"no {kind} for vendor {vendor!r}, but it has a {' and a '.join(other)}: oaax-manager fetch {other[0]} {vendor}")
        raise ResolveError(f"no {kind} for vendor {vendor!r}. Available: {', '.join(known) or 'none in this index'}")
    where = ""
    if kind == "runtime":
        host_os, host_arch = host_platform()
        want_os, want_arch = os or host_os, arch or host_arch
        platforms = sorted({f"{a.os}-{a.arch}" for a in candidates})
        candidates = [a for a in candidates if a.os == want_os and a.arch == want_arch]
        where = f" for {want_os}-{want_arch}"
        if not candidates:
            raise ResolveError(
                f"no {vendor} runtime for {want_os}-{want_arch}. Available for {vendor}: {', '.join(platforms)}. "
                "Pass --os/--arch to fetch a build for another machine."
            )
    if version:
        versions = sorted({a.version for a in candidates}, key=version_key)
        candidates = [a for a in candidates if a.version == version]
        if not candidates:
            raise ResolveError(f"no {kind} {vendor} version {version}{where}. Versions available{where}: {', '.join(versions)}")
    if variant == "auto":
        variant = _auto_variant(kind, vendor, os, arch, index)
    if variant:  # before the newest-version pick: the newest version may not have the build you asked for
        wanted = [a for a in candidates if a.variant == variant]
        if not wanted:
            have = sorted({a.variant for a in candidates if a.variant})
            raise ResolveError(
                f"no {vendor} {kind} with variant {variant!r}{where}. "
                + (f"Variants available{where}: {', '.join(have)}." if have else "It has no variants: leave --variant out.")
                + (" Pass --os/--arch to look at another platform." if kind == "runtime" else "")
            )
        candidates = wanted
    if not version:  # default: the newest version that exists for this platform (and variant)
        newest = max(version_key(a.version) for a in candidates)
        candidates = [a for a in candidates if version_key(a.version) == newest]
    if len(candidates) > 1:
        options = ", ".join(sorted(a.variant or "-" for a in candidates))
        raise ResolveError(f"several builds match; choose one with --variant ({options}), or `--variant auto` to use what `oaax-manager scan` finds on this machine")
    return candidates[0]


def _auto_variant(kind: str, vendor: str, os: str | None, arch: str | None, index: list[Artifact]) -> str | None:
    """`variant="auto"`: the best build the scan finds usable on this machine, or an error saying why there is none."""
    if kind != "runtime":
        raise ResolveError("--variant auto only applies to runtimes")
    if os or arch:
        raise ResolveError("--variant auto looks at this machine: do not combine it with --os/--arch")
    report = scan_machine(index)
    runtime = report.runtime(vendor)
    if runtime is None:
        raise ResolveError(f"--variant auto does not know how to check {vendor!r}: choose a variant yourself")
    if not runtime.usable:
        raise ResolveError(f"--variant auto: {vendor} cannot be used on this machine ({report.why_not(vendor)}). "
                           f"Details: oaax-manager scan --vendor {vendor}. "
                           "If its libraries are installed where the loader does not look, choose --variant yourself.")
    return runtime.usable[0]  # best first; None (no variants) when the vendor has a single build


def fetch(artifact: Artifact, output: str | Path = ".", *, force: bool = False, log: Log = None) -> Path:
    """Download one artifact into `output`, verified against the index's size and sha256, and return where it is.

    Runtimes are extracted into a directory (see `runtime_library`); toolchains (Docker tars) and wheels stay one file.
    Repeating the call is cheap: what is already there and verified is kept. `force` (toolchains and wheels) downloads again.
    Raises FetchError (an OaaxError) on network, verification or disk problems. `log` receives progress lines and turns on
    the progress bar on stderr; without it nothing is printed.
    """
    token = show_progress.set(log is not None)
    try:
        out = Path(output)
        say = log or (lambda _line: None)
        if artifact.kind != "runtime":
            return _fetch_file(artifact, out, force, say)
        if force:
            raise FetchError("--force only applies to toolchains and wheels; delete the runtime directory to fetch it again")
        return _fetch_runtime(artifact, out, say)
    finally:
        show_progress.reset(token)


def local_filename(a: Artifact) -> str:
    """The version is part of the name, so fetching 2.1.0 into the same output never replaces the verified 2.0.0 (nor shares its .part).
    A wheel keeps its name as published: pip and uv refuse a renamed one."""
    path = Path(a.filename)
    return a.filename if a.kind == "wheel" or a.version in a.filename else f"{path.stem}-{a.version}{path.suffix}"


def _fetch_file(a: Artifact, out: Path, force: bool, log: Callable[[str], None]) -> Path:
    """Toolchains and wheels: one verified file, nothing extracted."""
    dest = out / local_filename(a)
    if dest.parent.resolve() != out.resolve():  # the name's own directory, not where dest points: the tar may be a link to another disk
        raise FetchError(f"refusing to write outside {out}")
    if dest.is_dir():
        raise FetchError(f"{dest} is a directory")
    with fetch_lock(dest):
        verified = False
        if dest.is_file() and not force and dest.stat().st_size == a.size:  # another size cannot match: no need to hash it
            log(f"Checking the existing {dest.name} ({human_size(a.size)}); hashing it can take a while ...")
            verified = sha256_file(dest) == a.sha256
        if verified:
            log(f"{dest} is already downloaded and verified")
        else:
            log(f"Downloading {describe(a)} ({human_size(a.size)})")
            check_disk_space(out, a.size - part_bytes(dest))
            download(a.url, dest, a.size, a.sha256)
            log(f"Verified sha256 and saved {dest}")
    return dest


def _fetch_runtime(a: Artifact, out: Path, log: Callable[[str], None]) -> Path:
    name = "-".join(["runtime", a.vendor, a.version, a.os, a.arch] + ([a.variant] if a.variant else []))
    dest = out / name
    if dest.parent.resolve() != out.resolve():
        raise FetchError(f"refusing to write outside {out}")
    with fetch_lock(dest):
        if dest.exists() or dest.is_symlink():
            return _report_existing(dest, a, log)
        log(f"Downloading {describe(a)} ({human_size(a.size)})")
        archive = out / f"{name}-{a.filename}"
        check_disk_space(out, 3 * a.size - part_bytes(archive))  # archive + extracted files, minus what an interrupted run already downloaded
        if archive.is_file() and sha256_file(archive) == a.sha256:  # kept by an interrupted extraction: verified, nothing to download
            log(f"Using the verified archive left by an earlier run: {archive}")
        else:
            download(a.url, archive, a.size, a.sha256)
        try:
            files = safe_extract(archive, dest, a.sha256)
        except Exception:
            _discard(archive)  # refused or broken: the verified archive is useless
            raise
        _discard(archive)  # extracted: no longer needed. Not on Ctrl-C: the next run extracts it without downloading again
    log(f"Verified and extracted {len(files)} files to {dest}")
    return dest


def _discard(archive: Path) -> None:
    with contextlib.suppress(OSError):  # a locked archive must not turn a good extraction into an error
        archive.unlink(missing_ok=True)


def _report_existing(dest: Path, a: Artifact, log: Callable[[str], None]) -> Path:
    """An existing target counts as done only if this tool completed it for this exact build and its files are still what was extracted."""
    log(f"Checking the extracted files of {dest} (hashing them can take a while) ...")
    files = verify_extracted(dest, a.sha256)
    if files is None:
        raise FetchError(f"{dest} exists but was not completed by this oaax-manager for this build; delete it and run again")
    log(f"{dest} is already fetched: its {len(files)} files still match the sha256 and permissions recorded when they were extracted "
        f"from the verified archive ({a.sha256[:12]}...); files you added are not checked; delete it to fetch again")
    return dest


def runtime_library(directory: str | Path) -> Path | None:
    """The OAAX runtime library inside a fetched runtime directory (libRuntimeLibrary.so or RuntimeLibrary.dll), or None."""
    root = Path(directory)
    return next((p for p in sorted(root.rglob("*")) if p.name in RUNTIME_LIBRARIES and p.is_file()), None)
