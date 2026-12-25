"""The public Python API: everything the command line does, as functions that return values and print nothing.

    import oaax_manager as oaax

    report = oaax.scan()                                              # which accelerators are here, which runtime fits
    got = oaax.fetch("runtime", "intel", "downloads")                 # verified download; runtimes are extracted
    got.runtime_library                                               # .../libRuntimeLibrary.so  (or RuntimeLibrary.dll)
    artifact = oaax.resolve("toolchain", "intel")                     # dry run: which entry would be fetched
    oaax.download(artifact, "downloads", progress=lambda done, total: ...)

Conventions (the command line follows the same ones):
- `kind`, `vendor` are positional; every other option is keyword-only and spelled like the long flag (`--arch` is `arch=`).
- Kind, OS, architecture and format may be given as the enums of `oaax_manager` or as plain strings; a value this version
  does not know is passed on as it is, so a newer index keeps working.
- Nothing is printed. Progress lines go to `logging.getLogger("oaax_manager")` at INFO, byte progress to the `progress` callback.
- Errors derive from `OaaxError`: `ResolveError` (no match, or several), `FetchError`, `IndexLoadError`.

The names listed in `oaax_manager.__all__` follow semantic versioning (see the README for the policy).
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Union

from ._scan import Report
from ._scan import scan as _scan
from ._download import (
    FetchError, check_disk_space, download as _download, fetch_lock, part_bytes, progress_hook, safe_extract, sha256_file, verify_extracted,
)
from ._enums import Arch, Format, Kind, OS, Variant, Vendor, plain
from ._errors import OaaxError
from ._index import Artifact, Index, host_platform, load_index, version_key
from ._system import System

log = logging.getLogger("oaax_manager")
Progress = Optional[Callable[[int, int], None]]  # called with (bytes done, bytes total) while a file downloads
IndexLike = Union[Index, list, str, Path, None]  # an Index, any list of Artifact, a path to an index file, or None for the packaged one
RUNTIME_LIBRARIES = ("libRuntimeLibrary.so", "RuntimeLibrary.dll")
DEFAULT_FORMAT = {"toolchain": "docker-tar"}  # what a kind means when --format is left out; a later format never changes that
RUNTIME_FORMATS = (None, "tar.gz")  # what `fetch` can extract for a runtime; a newer index may add others


class ResolveError(OaaxError):
    """No artifact, or more than one, matches the request: the message says what to specify.
    `candidates` holds the entries that still matched when the request was ambiguous (empty otherwise)."""

    def __init__(self, message: str, candidates: list | None = None):
        super().__init__(message)
        self.candidates = list(candidates or [])


@dataclass(frozen=True)
class Fetched:
    """What `fetch` and `download` return. Read its attributes; do not construct or unpack it (fields may be added)."""

    artifact: Artifact
    path: Path  # the extracted runtime directory, or the downloaded file (a toolchain .tar, a .whl); absolute
    runtime_library: Optional[Path] = None  # libRuntimeLibrary.so / RuntimeLibrary.dll of a runtime; None for anything else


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
    if a.format:
        parts.append(a.format)
    if a.kind == "runtime":
        parts.append(f"{a.os}-{a.arch}")
    return " ".join(parts)


def _index(index: IndexLike) -> list:
    return index if isinstance(index, list) else load_index(index)


def list_artifacts(*, kind: Kind | str | None = None, vendor: Vendor | str | None = None, index: IndexLike = None) -> list[Artifact]:
    """The entries of the index (the packaged one by default), optionally of one kind and vendor, in a stable order."""
    kind, vendor = plain(kind), plain(vendor)
    rows = [a for a in _index(index) if kind in (None, a.kind) and vendor in (None, a.vendor)]
    return sorted(rows, key=lambda a: (a.kind, a.vendor, a.os, a.arch, a.variant or "", a.format or "", version_key(a.version)))


def scan(*, index: IndexLike = None) -> Report:
    """Which accelerators this machine has and whether an OAAX runtime can use them. Read-only; never raises for an OS it
    cannot scan (`Report.supported` is False). `Report.to_dict()` is the `oaax-manager scan --json` document."""
    return _scan(System(), _index(index))


def resolve(kind: Kind | str, vendor: Vendor | str, *, version: str | None = None, variant: Variant | str | None = None,
            os: OS | str | None = None, arch: Arch | str | None = None, format: Format | str | None = None,
            index: IndexLike = None) -> Artifact:
    """Pick exactly one artifact without downloading, or explain what to specify; never guess between variants or formats.

    Runtimes default to this machine's `os` and `arch`. Without `version` the newest release of each build (variant, format)
    is taken (a release of oaax-manager holds one version of each build), so several variants are always a choice. `variant="auto"`
    takes the build `scan()` recommends here.
    """
    index = _index(index)
    kind, vendor, variant = plain(kind), plain(vendor), plain(variant)
    os, arch, format = plain(os), plain(arch), plain(format)
    kinds = sorted({a.kind for a in index})
    candidates = [a for a in index if a.kind == kind and a.vendor == vendor]
    if not candidates:
        known = sorted({a.vendor for a in index if a.kind == kind})
        other = sorted({a.kind for a in index if a.vendor == vendor})
        if kind not in kinds and kind not in {k.value for k in Kind}:
            raise ResolveError(f"unknown kind {kind!r}. Available: {', '.join(kinds) or 'none in this index'}")
        if other:
            raise ResolveError(f"no {kind} for vendor {vendor!r}, but it has a {' and a '.join(other)}: oaax-manager fetch {other[0]} {vendor}")
        raise ResolveError(f"no {kind} for vendor {vendor!r}. Available: {', '.join(known) or 'none in this index'}")
    per_platform = any(a.os != "any" or a.arch != "any" for a in candidates)  # the index says which kinds are built per platform
    if (os or arch) and not per_platform:
        raise ResolveError(f"--os/--arch only apply to runtimes (a {kind} runs on any OS)")
    where = ""
    if per_platform:
        host_os, host_arch = host_platform()
        want_os, want_arch = os or host_os, arch or host_arch
        platforms = sorted({f"{a.os}-{a.arch}" for a in candidates})
        candidates = [a for a in candidates if a.os in ("any", want_os) and a.arch in ("any", want_arch)]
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
    if kind == "runtime":  # a format this version cannot extract must not hide the newest one it can
        usable = [a for a in candidates if a.format in RUNTIME_FORMATS]
        candidates = usable or candidates
    if not format and kind in DEFAULT_FORMAT and DEFAULT_FORMAT[kind] in {a.format for a in candidates}:
        format = DEFAULT_FORMAT[kind]
    if format:
        have = sorted({a.format for a in candidates if a.format})
        candidates = [a for a in candidates if a.format == format]
        if not candidates:
            raise ResolveError(f"no {vendor} {kind} with format {format!r}{where}. " + (f"Formats available: {', '.join(have)}." if have else "It has no formats: leave --format out."))
    if variant == Variant.AUTO:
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
    candidates = _newest_builds(candidates)
    if len(candidates) > 1:
        options = []
        for field, flag in (("variant", "--variant"), ("format", "--format")):
            values = sorted({getattr(a, field) or "-" for a in candidates})
            if len(values) > 1:
                options.append(f"{flag} ({', '.join(values)})")
        hint = ", or `--variant auto` to use what `oaax-manager scan` finds on this machine" if kind == "runtime" else ""
        raise ResolveError(f"several builds match; choose one with {' and '.join(options) or 'more options'}{hint}", candidates)
    return candidates[0]


def _newest_builds(candidates: list) -> list:
    """The newest version of each build. A newer version of one variant must not hide another (DEEPX: one per DX-RT version)."""
    newest: dict = {}
    for a in candidates:
        build = (a.variant, a.format, a.os, a.arch)
        if build not in newest or version_key(a.version) > version_key(newest[build].version):
            newest[build] = a
    return list(newest.values())


def toolchain_variant(index: list, vendor: str, runtime_variant: str | None) -> str | None:
    """The toolchain build whose models the runtime variant can load: its name is part of the runtime's
    (toolchain `dxrt3.3.2`, runtime `ubuntu22.04-dxrt3.3.2`). None when the toolchain has no variants."""
    parts = set((runtime_variant or "").split("-"))
    return next((a.variant for a in index if a.kind == "toolchain" and a.vendor == vendor and a.variant in parts), None)


def _auto_variant(kind: str, vendor: str, os: str | None, arch: str | None, index: list) -> str | None:
    """`variant="auto"`: the best build the scan finds usable on this machine, or an error saying why there is none."""
    if kind != "runtime":
        raise ResolveError("--variant auto only applies to runtimes")
    if os or arch:
        raise ResolveError("--variant auto looks at this machine: do not combine it with --os/--arch")
    report = _scan(System(), index)
    if not report.supported:
        raise ResolveError(f"--variant auto: {report.reason}")
    runtime = report.runtime(vendor)
    if runtime is None:
        raise ResolveError(f"--variant auto does not know how to check {vendor!r}: choose a variant yourself")
    if not runtime.ready:
        raise ResolveError(f"--variant auto: {vendor} cannot be used on this machine ({report.why_not(vendor)}). "
                           f"Details: oaax-manager scan {vendor}. "
                           "If its libraries are installed where the loader does not look, choose --variant yourself.")
    if runtime.recommended:
        log.info("--variant auto: using %s (see `oaax-manager scan`)", runtime.recommended)
    return runtime.recommended


def fetch(kind: Kind | str, vendor: Vendor | str, output: str | Path, *, version: str | None = None, variant: Variant | str | None = None,
          os: OS | str | None = None, arch: Arch | str | None = None, format: Format | str | None = None, force: bool = False,
          progress: Progress = None, index: IndexLike = None) -> Fetched:
    """`resolve(...)` then `download(...)`: the verified artifact in the `output` directory.

    `output` is required (a toolchain is gigabytes: a default would eventually fill somebody's working directory).
    """
    artifact = resolve(kind, vendor, version=version, variant=variant, os=os, arch=arch, format=format, index=index)
    return download(artifact, output, force=force, progress=progress)


def download(artifact: Artifact, output: str | Path, *, force: bool = False, progress: Progress = None) -> Fetched:
    """Download one artifact (from `resolve` or `list_artifacts`) into `output`, verified against its size and sha256.

    Runtimes are extracted into a directory; toolchains (Docker tars) and wheels stay one file. Repeating the call is cheap:
    what is already there and verified is kept; `force` (files only) downloads again. Raises FetchError (an OaaxError) on
    network, verification or disk problems; `progress(done, total)` sees the bytes of the transfer.
    """
    token = progress_hook.set(progress)
    try:
        out = Path(output).absolute()
        if artifact.kind != "runtime":
            return Fetched(artifact, _fetch_file(artifact, out, force))
        if force:
            raise FetchError("--force only applies to toolchains and wheels; delete the runtime directory to fetch it again")
        directory = _fetch_runtime(artifact, out)
        return Fetched(artifact, directory, _runtime_library(directory))
    except OSError as exc:  # unwritable or conflicting output path, disk errors
        raise FetchError(f"{exc} (check that the output directory exists and is writable)") from exc
    finally:
        progress_hook.reset(token)


def local_filename(a: Artifact) -> str:
    """The version is part of the name, so fetching 2.1.0 into the same output never replaces the verified 2.0.0 (nor shares its .part).
    A wheel keeps its name as published: pip and uv refuse a renamed one."""
    if a.format == "wheel":
        return a.filename
    base, dot, extension = a.filename.partition(".")
    extra = [] if a.version in a.filename else [a.version]
    extra += [x for x in (a.variant, None if a.os == "any" else a.os, None if a.arch == "any" else a.arch) if x]  # builds of one version must not share a name
    return "-".join([base, *extra]) + dot + extension


def _fetch_file(a: Artifact, out: Path, force: bool) -> Path:
    """Toolchains and wheels (and any file kind a newer index adds): one verified file, nothing extracted."""
    dest = out / local_filename(a)
    if dest.parent.resolve() != out.resolve():  # the name's own directory, not where dest points: the tar may be a link to another disk
        raise FetchError(f"refusing to write outside {out}")
    if dest.is_dir():
        raise FetchError(f"{dest} is a directory")
    with fetch_lock(dest):
        verified = False
        if dest.is_file() and not force and dest.stat().st_size == a.size:  # another size cannot match: no need to hash it
            log.info("Checking the existing %s (%s); hashing it can take a while ...", dest.name, human_size(a.size))
            verified = sha256_file(dest) == a.sha256
        if verified:
            log.info("%s is already downloaded and verified", dest)
        else:
            log.info("Downloading %s (%s)", describe(a), human_size(a.size))
            check_disk_space(out, a.size - part_bytes(dest))
            _download(a.url, dest, a.size, a.sha256)
            log.info("Verified sha256 and saved %s", dest)
    return dest


def _fetch_runtime(a: Artifact, out: Path) -> Path:
    if a.format not in RUNTIME_FORMATS:
        raise FetchError(f"this runtime is delivered as {a.format!r}, which this oaax-manager cannot extract: pip install --upgrade oaax-manager")
    name = "-".join(["runtime", a.vendor, a.version, a.os, a.arch] + ([a.variant] if a.variant else []))
    dest = out / name
    if dest.parent.resolve() != out.resolve():
        raise FetchError(f"refusing to write outside {out}")
    with fetch_lock(dest):
        if dest.exists() or dest.is_symlink():
            return _report_existing(dest, a)
        log.info("Downloading %s (%s)", describe(a), human_size(a.size))
        archive = out / f"{name}-{a.filename}"
        check_disk_space(out, 3 * a.size - part_bytes(archive))  # archive + extracted files, minus what an interrupted run already downloaded
        if archive.is_file() and sha256_file(archive) == a.sha256:  # kept by an interrupted extraction: verified, nothing to download
            log.info("Using the verified archive left by an earlier run: %s", archive)
        else:
            _download(a.url, archive, a.size, a.sha256)
        try:
            files = safe_extract(archive, dest, a.sha256)
        except Exception:
            _discard(archive)  # refused or broken: the verified archive is useless
            raise
        _discard(archive)  # extracted: no longer needed. Not on Ctrl-C: the next run extracts it without downloading again
    log.info("Verified and extracted %d files to %s", len(files), dest)
    return dest


def _discard(archive: Path) -> None:
    with contextlib.suppress(OSError):  # a locked archive must not turn a good extraction into an error
        archive.unlink(missing_ok=True)


def _report_existing(dest: Path, a: Artifact) -> Path:
    """An existing target counts as done only if this tool completed it for this exact build and its files are still what was extracted."""
    log.info("Checking the extracted files of %s (hashing them can take a while) ...", dest)
    files = verify_extracted(dest, a.sha256)
    if files is None:
        raise FetchError(f"{dest} exists but was not completed by this oaax-manager for this build; delete it and run again")
    log.info("%s is already fetched: its %d files still match the sha256 and permissions recorded when they were extracted "
             "from the verified archive (%s...); files you added are not checked; delete it to fetch again", dest, len(files), a.sha256[:12])
    return dest


def _runtime_library(directory: Path) -> Path | None:
    return next((p for p in sorted(directory.rglob("*")) if p.name in RUNTIME_LIBRARIES and p.is_file()), None)
