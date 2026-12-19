"""Command line: `oaax-manager list`, `scan` and `fetch`. A thin layer over the public API in `api.py`: it parses arguments,
prints, and turns errors into exit codes.

Exit codes (stable): 0 done; 1 `scan VENDOR` says the runtime cannot be used here; 2 wrong command line; 3 no artifact (or several)
matches; 4 download, verification or disk problem; 5 the index cannot be read; 130 interrupted.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__
from .api import ResolveError, human_size, list_artifacts, log, resolve, download, scan
from ._download import FetchError, terminal_progress
from .enums import VENDOR_DESCRIPTIONS, Format, Kind
from .errors import OaaxError
from .index import Artifact, IndexLoadError, host_platform, load_index, version_key
from ._scan import render, to_dict

EXIT_NOT_USABLE, EXIT_USAGE, EXIT_NO_MATCH, EXIT_FETCH, EXIT_INDEX, EXIT_INTERRUPTED = 1, 2, 3, 4, 5, 130


class UserError(OaaxError):
    """A mistake in the command line or an unsupported request: printed without traceback."""


def quote(path: Path) -> str:
    """Shell-safe spelling of a path for a command we print for the user to copy."""
    return subprocess.list2cmdline([str(path)]) if sys.platform == "win32" else shlex.quote(str(path))


def emit(document: dict) -> None:
    """Every --json output is an object with a `schema` marker; readers ignore keys they do not know."""
    print(json.dumps({"schema": 1, "tool": __version__, **document}, indent=2))


def only_here(rows: list[Artifact], index: list[Artifact]) -> list[Artifact]:
    """What can be used on this machine: runtimes of this OS and CPU, minus the builds `scan` finds unusable for the chip it
    knows; toolchains run anywhere."""
    host_os, host_arch = host_platform()
    report = scan(index=index)
    usable = {r.vendor: set(r.usable) for r in report.runtimes if r.ready}
    checked = set(report.checked)  # a vendor the scan can check, and found nothing usable for, is not "here"
    return [a for a in rows if a.kind != Kind.RUNTIME or (
        a.matches_host(host_os, host_arch) and (a.vendor not in checked or a.variant in usable.get(a.vendor, set())))]


def summary(rows: list[Artifact]) -> list[tuple]:
    """One row per vendor: what it is, and the single version of each kind this release holds."""
    out = []
    for vendor in sorted({a.vendor for a in rows}):
        mine = [a for a in rows if a.vendor == vendor]
        versions = lambda kind: ", ".join(sorted({a.version for a in mine if a.kind == kind}, key=version_key)) or "-"  # noqa: E731
        platforms = sorted({f"{a.os}-{a.arch}" for a in mine if a.kind == Kind.RUNTIME})
        out.append((str(vendor), VENDOR_DESCRIPTIONS.get(vendor, ""), versions(Kind.RUNTIME), versions(Kind.TOOLCHAIN), ", ".join(platforms) or "-"))
    return out


def cmd_list(args: argparse.Namespace, index: list[Artifact]) -> int:
    host_os, host_arch = host_platform()
    rows = list_artifacts(kind=args.kind, vendor=args.vendor, index=index)
    if args.here:
        rows = only_here(rows, index)
    if args.summary:
        if args.json:
            emit({"vendors": [dict(zip(("vendor", "description", "runtime", "toolchain", "platforms"), r)) for r in summary(rows)]})
            return 0
        table = [("VENDOR", "FOR", "RUNTIME", "TOOLCHAIN", "PLATFORMS")] + summary(rows)
        widths = [max(len(r[i]) for r in table) for i in range(5)]
        for row in table:
            print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
        print("\nOne version of each per release. `oaax-manager scan` says which of these fit this machine; `list --vendor V` shows every build.")
        return 0
    if args.json:
        emit({"artifacts": [dataclasses.asdict(a) for a in rows]})
        return 0
    if not rows:
        raise UserError("no artifact matches this filter (run `oaax-manager list` to see everything)")
    header = ("KIND", "VENDOR", "VERSION", "VARIANT", "FORMAT", "OS", "ARCH", "SIZE", "")
    table = [header] + [
        (a.kind, a.vendor, a.version, a.variant or "-", a.format or "-", a.os, a.arch, human_size(a.size),
         "*" if a.kind == "runtime" and a.matches_host(host_os, host_arch) else "")
        for a in rows
    ]
    widths = [max(len(r[i]) for r in table) for i in range(len(header))]
    for row in table:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
    print(f"\n* = runtime that fits this OS and CPU ({host_os}-{host_arch}); choose with --variant when several are marked."
          "\nToolchains (Docker images and Python wheels) run on any OS.")
    return 0


def cmd_scan(args: argparse.Namespace, index: list[Artifact]) -> int:
    """Exit 0 when the scan ran; with a VENDOR, 1 when that runtime cannot be used here (for scripts)."""
    vendors = sorted({a.vendor for a in index if a.kind == Kind.RUNTIME})
    if args.vendor and args.vendor not in vendors:
        raise UserError(f"no runtime for vendor {args.vendor!r}. Available: {', '.join(vendors)}")
    report = scan(index=index)
    if not report.supported and not args.json:
        raise UserError(report.reason)
    if args.json:
        emit(to_dict(report))
    else:
        print(render(report, args.vendor))
        print(next_steps(report, index, args.vendor))
    runtime = report.runtime(args.vendor) if args.vendor else None
    return EXIT_NOT_USABLE if args.vendor and not (runtime and runtime.ready) else 0


def next_steps(report, index: list[Artifact], only: str | None = None) -> str:
    """What to run after a scan, for runtimes (shown with each chip above) and for converting models."""
    ready = [r for r in report.recommended if only in (None, r.vendor)]
    if not ready:
        return ""
    lines = ["", "To convert a model for these (the runtime above runs it):"]
    for r in ready:
        formats = sorted({a.format for a in index if a.kind == Kind.TOOLCHAIN and a.vendor == r.vendor and a.format})
        if not formats:
            continue
        lines.append(f"    oaax-manager fetch toolchain {r.vendor}" + ("" if report.docker else "   (needs Docker, which was not found)"))
        if Format.WHEEL in formats:
            lines.append(f"    oaax-manager fetch toolchain {r.vendor} --format wheel   (Python package, no Docker)")
    return "\n".join(lines) if len(lines) > 2 else ""


def detect_vendor(kind: str, index: list[Artifact]) -> tuple[str, str | None]:
    """`fetch KIND` without a vendor: the accelerator found on this machine, else the CPU. Several accelerators: ask."""
    report = scan(index=index)
    if not report.supported:
        raise UserError(f"name a vendor: {report.reason}")
    found = [r for r in report.recommended if r.vendor != "cpu"]
    if len(found) > 1:
        options = "\n".join(f"  oaax-manager fetch {kind} {r.vendor}" + (f" --variant {r.recommended}" if r.recommended and kind == Kind.RUNTIME else "") for r in found)
        raise UserError(f"several accelerators are usable here; choose one:\n{options}")
    pick = (found or report.recommended or [None])[0]
    if pick is None:
        raise UserError("no runtime is usable on this machine (see `oaax-manager scan` for what to fix); name a vendor to fetch anyway")
    return pick.vendor, pick.recommended if kind == Kind.RUNTIME else None


def cmd_fetch(args: argparse.Namespace, index: list[Artifact]) -> int:
    if args.force and args.kind == Kind.RUNTIME:
        raise UserError("--force only applies to toolchains; delete the runtime directory to fetch it again")
    if not args.vendor:
        args.vendor, detected = detect_vendor(args.kind, index)
        args.variant = args.variant or detected
        log.info("no vendor given: using %s, the best match for this machine (see `oaax-manager scan`)", args.vendor)
    artifact = resolve(args.kind, args.vendor, version=args.version, variant=args.variant, os=args.os, arch=args.arch,
                       format=args.format, index=index)
    got = download(artifact, args.output, force=args.force, progress=None if args.json else terminal_progress)
    if args.json:
        emit({"artifact": dataclasses.asdict(artifact), "path": str(got.path),
              "runtime_library": str(got.runtime_library) if got.runtime_library else None})
    elif artifact.format == Format.WHEEL:
        print(f"Install it with:  uv tool install {quote(got.path)}")
    elif artifact.kind == Kind.TOOLCHAIN:
        print(f"Load it into Docker with:  docker load -i {quote(got.path)}\n(the image name and tag come from the tar; check `docker image ls`)")
    elif got.runtime_library:
        print(f"Runtime library: {got.runtime_library}")
    return 0


class Parser(argparse.ArgumentParser):
    """Exit code 2 for a wrong command line (argparse's own), and no abbreviations: a new flag must never change what `--v` means."""

    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter, **kwargs)  # the epilog keeps its lines


NEXT = ("Next: `oaax-manager scan` shows what fits this machine, `oaax-manager list --summary` shows every vendor, "
        "`oaax-manager fetch --help` the options.")


def cmd_start(args: argparse.Namespace, index: list[Artifact]) -> int:
    """`oaax-manager` alone: what this machine can use, then the commands."""
    report = scan(index=index)
    print(render(report) if report.supported else report.reason)
    print(next_steps(report, index))
    print("\nCommands:\n  oaax-manager scan                what fits this machine\n  oaax-manager list --summary      every vendor in this release"
          "\n  oaax-manager fetch runtime       download the runtime for this machine\n  oaax-manager fetch toolchain     download the model converter"
          "\n  oaax-manager --help              all options")
    return 0


def vendors_in_release() -> str:
    try:
        return ", ".join(sorted({a.vendor for a in load_index()}))
    except OaaxError:
        return ""


def build_parser() -> argparse.ArgumentParser:
    common = Parser(add_help=False)  # global options work before and after the subcommand
    common.add_argument("--index", default=argparse.SUPPRESS, help="use this index.json instead of the packaged one (tests, private builds)")
    common.add_argument("--base-url", default=argparse.SUPPRESS, help="download from this store instead (a mirror, or `python -m http.server`): https, or http on localhost")
    parser = Parser(prog="oaax-manager", parents=[common], description="List and fetch OAAX runtimes, toolchains and conversion wheels.",
                    epilog="exit codes: 0 done, 1 `scan VENDOR`: not usable here, 2 wrong command line, 3 no (or several) matching artifact, "
                           "4 download failed, 5 index unreadable, 130 interrupted\n\nvendors in this release: " + vendors_in_release() + "\n`oaax-manager scan` shows which of them fit this machine.")
    parser.add_argument("--version", action="version", version=f"oaax-manager {__version__}")
    sub = parser.add_subparsers(dest="command", parser_class=Parser)  # no command: the guided start
    add = lambda name, **kw: sub.add_parser(name, parents=[common], **kw)  # noqa: E731

    p_list = add("list", help="show the available artifacts")
    p_list.add_argument("--kind", help="runtime | toolchain")
    p_list.add_argument("--vendor")
    p_list.add_argument("--summary", action="store_true", help="one row per vendor: what it is for, which versions, which platforms")
    p_list.add_argument("--here", action="store_true", help="only what can be used on this machine (OS, CPU, and the builds `scan` finds usable)")
    p_list.add_argument("--json", action="store_true", help="machine-readable output")
    p_list.set_defaults(func=cmd_list)

    p_scan = add("scan", help="check which accelerators this machine has and whether a runtime can use them")
    p_scan.add_argument("vendor", nargs="?", help="only this runtime (see `list`); exit code 1 if it cannot be used here")
    p_scan.add_argument("--json", action="store_true", help="machine-readable output")
    p_scan.set_defaults(func=cmd_scan)

    p_fetch = add("fetch", help="download and verify one artifact")
    p_fetch.add_argument("kind", help="runtime | toolchain (see `oaax-manager list`)")
    p_fetch.add_argument("vendor", nargs="?", help="see `oaax-manager list --summary`; left out: the accelerator found on this machine, else the CPU")
    p_fetch.add_argument("--artifact-version", dest="version", help="default: the newest version available for your platform; `2` means the newest 2.x")
    p_fetch.add_argument("--variant", help="needed when several builds exist (e.g. cuda12); `auto` takes the one `scan` recommends for this machine")
    p_fetch.add_argument("--format", help="needed when a toolchain comes in several formats (docker-tar | wheel)")
    p_fetch.add_argument("--os", help="runtimes only; default: this machine")
    p_fetch.add_argument("--arch", help="runtimes only; default: this machine")
    p_fetch.add_argument("-o", "--output", default=".", help="directory to write into (default: current directory)")
    p_fetch.add_argument("--force", action="store_true", help="toolchains: download again even if already present and verified")
    p_fetch.add_argument("--json", action="store_true", help="machine-readable result on stdout (progress goes to stderr)")
    p_fetch.set_defaults(func=cmd_fetch)
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 9):
        print(f"error: oaax-manager needs Python 3.9 or newer (this is {sys.version.split()[0]})", file=sys.stderr)
        return 1
    args = build_parser().parse_args(argv)
    if args.command is None:
        args.func = cmd_start
    sys.stdout.reconfigure(line_buffering=True)  # piped (`| tee log`), stdout is block-buffered and printed after the progress lines of stderr
    handler = logging.StreamHandler(sys.stderr if getattr(args, "json", False) else sys.stdout)  # the library only logs; the CLI decides where the lines go
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    level = log.level
    log.setLevel(logging.INFO)
    try:
        # absent unless given: an argparse default would override a value given before the subcommand
        return args.func(args, load_index(getattr(args, "index", None), base_url=getattr(args, "base_url", None)))
    except UserError as exc:
        print(f"error: {exc}\n{NEXT}", file=sys.stderr)
        return EXIT_USAGE
    except ResolveError as exc:
        print(f"error: {exc}\n{NEXT}", file=sys.stderr)
        return EXIT_NO_MATCH
    except IndexLoadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INDEX
    except BrokenPipeError:  # `oaax-manager list | head`: the reader left, which is not an error
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # so the final flush at exit stays quiet too
        return 0
    except (FetchError, OSError) as exc:  # OSError: unwritable or conflicting output path, disk errors
        print(f"error: {exc}" + (" (check that the output directory, -o, exists and is writable)" if isinstance(exc, OSError) else ""), file=sys.stderr)
        return EXIT_FETCH
    except OaaxError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted (what was downloaded is kept; run the same command again to resume)", file=sys.stderr)
        return EXIT_INTERRUPTED
    finally:
        log.removeHandler(handler)
        log.setLevel(level)


def run() -> None:
    """Entry point for the zipapp (`-m oaax_manager.cli:run`): zipapp drops main()'s return value."""
    sys.exit(main())


if __name__ == "__main__":
    run()
