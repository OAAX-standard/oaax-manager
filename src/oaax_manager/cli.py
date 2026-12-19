"""Command line: `oaax-manager list`, `scan` and `fetch`. A thin layer over the public API in `api.py`: it parses arguments,
prints, and turns errors into exit codes."""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__
from .api import artifacts, fetch, find, human_size, runtime_library, scan_machine
from .errors import OaaxError
from .index import Artifact, host_platform, load_index
from .scan import render, to_dict


class UserError(OaaxError):
    """A mistake in the command line or an unsupported request: printed without traceback."""


def quote(path: Path) -> str:
    """Shell-safe spelling of a path for a command we print for the user to copy."""
    return subprocess.list2cmdline([str(path)]) if sys.platform == "win32" else shlex.quote(str(path))


def cmd_list(args: argparse.Namespace, index: list[Artifact]) -> int:
    host_os, host_arch = host_platform()
    rows = artifacts(index, kind=args.kind, vendor=args.vendor)
    if not rows:
        raise UserError("no artifact matches this filter (run `oaax-manager list` to see everything)")
    header = ("KIND", "VENDOR", "VERSION", "VARIANT", "OS", "ARCH", "SIZE", "")
    table = [header] + [
        (a.kind, a.vendor, a.version, a.variant or "-", a.os, a.arch, human_size(a.size),
         "*" if a.kind == "runtime" and a.matches_host(host_os, host_arch) else "")
        for a in rows
    ]
    widths = [max(len(r[i]) for r in table) for i in range(len(header))]
    for row in table:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
    print(f"\n* = runtime that fits this OS and CPU ({host_os}-{host_arch}); choose with --variant when several are marked."
          "\nToolchains are Docker images and wheels are Python packages: both run on any OS.")
    return 0


def cmd_scan(args: argparse.Namespace, index: list[Artifact]) -> int:
    """Exit 0 when the scan ran; with --vendor, 1 when that runtime cannot be used here (for scripts)."""
    vendors = sorted({a.vendor for a in index if a.kind == "runtime"})
    if args.vendor and args.vendor not in vendors:
        raise UserError(f"no runtime for vendor {args.vendor!r}. Available: {', '.join(vendors)}")
    report = scan_machine(index)
    if args.json:
        print(json.dumps(to_dict(report), indent=2))
    else:
        print(render(report, args.vendor))
    runtime = report.runtime(args.vendor) if args.vendor else None
    return 1 if args.vendor and not (runtime and runtime.usable) else 0


def cmd_fetch(args: argparse.Namespace, index: list[Artifact]) -> int:
    artifact = find(args.kind, args.vendor, version=args.version, variant=args.variant, os=args.os, arch=args.arch, index=index)
    if args.variant == "auto" and artifact.variant:
        print(f"--variant auto: using {artifact.variant} (see `oaax-manager scan`)")
    path = fetch(artifact, args.output, force=args.force, log=print)
    if artifact.kind == "wheel":
        print(f"Install it with:  uv tool install {quote(path)}")
    elif artifact.kind == "toolchain":
        print(f"Load it into Docker with:  docker load -i {quote(path)}\n(the image name and tag come from the tar; check `docker image ls`)")
    else:
        library = runtime_library(path)
        if library:
            print(f"Runtime library: {library}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="oaax-manager", description="List and fetch OAAX runtimes, toolchains and conversion wheels.")
    parser.add_argument("--version", action="version", version=f"oaax-manager {__version__}")
    parser.add_argument("--index", type=Path, help="use this index.json instead of the packaged one (mirrors, tests)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="show the available artifacts")
    p_list.add_argument("--kind", choices=("runtime", "toolchain", "wheel"))
    p_list.add_argument("--vendor")
    p_list.set_defaults(func=cmd_list)

    p_scan = sub.add_parser("scan", help="check which accelerators this machine has and whether a runtime can use them")
    p_scan.add_argument("--vendor", help="only this runtime (see `list`); exit code 1 if it cannot be used here")
    p_scan.add_argument("--json", action="store_true", help="machine-readable output")
    p_scan.set_defaults(func=cmd_scan)

    p_fetch = sub.add_parser("fetch", help="download and verify one artifact")
    p_fetch.add_argument("kind", choices=("runtime", "toolchain", "wheel"))
    p_fetch.add_argument("vendor", help="see `oaax-manager list` (e.g. cpu, intel, nvidia-ort, nvidia-trt, hailo, deepx)")
    p_fetch.add_argument("--artifact-version", dest="version", help="default: the newest version available for your platform")
    p_fetch.add_argument("--variant", help="needed when several builds exist (e.g. cuda12); `auto` takes the one `scan` recommends for this machine")
    p_fetch.add_argument("--os", choices=("linux", "windows", "macos"), help="runtimes only; default: this machine")
    p_fetch.add_argument("--arch", choices=("x86_64", "aarch64"), help="runtimes only; default: this machine")
    p_fetch.add_argument("-o", "--output", default=".", help="directory to write into (default: current directory)")
    p_fetch.add_argument("--force", action="store_true", help="toolchains and wheels: download again even if already present and verified")
    p_fetch.set_defaults(func=cmd_fetch)
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 9):
        print(f"error: oaax-manager needs Python 3.9 or newer (this is {sys.version.split()[0]})", file=sys.stderr)
        return 1
    args = build_parser().parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # piped (`| tee log`), stdout is block-buffered and printed after the progress lines of stderr
    try:
        return args.func(args, load_index(args.index))
    except OaaxError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:  # unwritable or conflicting output path, disk errors
        print(f"error: {exc} (check that the output directory, -o, exists and is writable)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted (what was downloaded is kept; run the same command again to resume)", file=sys.stderr)
        return 130


def run() -> None:
    """Entry point for the zipapp (`-m oaax_manager.cli:run`): zipapp drops main()'s return value."""
    sys.exit(main())


if __name__ == "__main__":
    run()
