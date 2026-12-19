# Changelog

All notable changes to oaax-manager. Versions follow [semver](https://semver.org/); the artifact index (`index.json`) is part of each release.

## [Unreleased]

- **Python library** (`import oaax_manager`): `list_artifacts`, `resolve`, `download`, `fetch`, `scan`, `load_index`, the `Kind`, `Vendor`, `Format`, `OS`, `Arch` and `Variant` enums (the way to call it; strings are accepted too, and `Artifact` fields are enum members when the value is known), and the errors `OaaxError`, `ResolveError`, `FetchError`, `IndexLoadError`. Same words as the command line; functions return values and print nothing (`progress=` callback and the `oaax_manager` logger); importing it changes nothing in the host process. The CLI is a thin layer over it.
- **Open index**: kinds, OS, architectures and formats come from `index.json`, not from the code, and an index with values this version does not know is still read (those entries stay plain strings). A newer index format asks for an upgrade. Toolchains carry a `format` (`docker-tar` | `wheel`), selected with `--format`, instead of the kind `wheel`.
- **CLI**: `--json` on `list`, `scan` and `fetch` (objects with `schema` and `tool`); `--base-url`; `scan VENDOR` takes the vendor positionally; `--artifact-version 2` picks the newest 2.x; no flag abbreviations; documented exit codes (3 no match, 4 download, 5 index).
- **Finding the arguments**: `oaax-manager` alone scans and prints the next commands; `fetch runtime|toolchain` without a vendor uses the accelerator found here (else the CPU); `list --summary` (one row per vendor), `list --here`; `scan` ends with how to convert a model; errors end with a `Next:` line; `--help` names the vendors; `Report.recommended` and `Vendor.description` in the library.
- Release policy: the index holds one version of each build (`tools/gen_index.py` replaces the older one; a test enforces it), so a release always fetches the same version.
- README: library section, stability policy and exit codes.

## [0.2.0] - 2026-10-30

- `oaax-manager scan [VENDOR] [--json]`: which accelerators this machine has (CPU, Intel, NVIDIA incl. Jetson and DGX Spark, Hailo, DeepX; Linux and Windows) and whether an OAAX runtime can use them: driver, OS, glibc, libraries and versions are checked against the requirements of the OAAX docs, the first fix is named, and the `fetch` command is printed. Read-only: no root, nothing installed or loaded, tools run from an empty temporary directory.
- `fetch runtime <vendor> --variant auto` fetches the build `scan` recommends (default behaviour is unchanged: `fetch` still never guesses between variants).
- `fetch toolchain <vendor> --format wheel`: the Python conversion wheel of the NVIDIA TensorRT toolchain (`nvidia-trt`) is indexed and downloaded with a pinned sha256, under its published name (pip and uv refuse a renamed wheel), then `uv tool install <file>`. The index has 44 artifacts (+1 wheel); the other 43 are identical.
- `list` footer: `*` is said to mean "fits this OS and CPU", with the hint to choose with `--variant` when several are marked, instead of "runtime for this machine" (several CUDA, HailoRT or Ubuntu builds are starred together).
- README: no release version in the status line or the install examples (`<version>` placeholders); a test keeps it that way.

## [0.1.2] - 2026-10-30

- The PyPI project page has its own, shorter readme (`README.pypi.md`): what OAAX is, install, the commands, what a fetch guarantees, links. The GitHub README is unchanged. No code or index change: the artifact index is identical to 0.1.1.

## [0.1.1] - 2026-10-29

- Index refreshed: the nine Hailo 2.0.0 artifacts (8 runtimes, the toolchain) were re-uploaded on 2026-10-28 with the reselect and input-order fixes, so the pinned sha256 of 0.1.0 no longer matched and `fetch runtime hailo` failed verification. Nothing else changed: the other 34 entries are identical.

## [0.1.0] - 2026-10-27

First release.

- `oaax-manager list` shows every OAAX 2.0 runtime and conversion toolchain in the artifact store (43 artifacts: 37 runtimes, 6 toolchains), marking the runtimes that fit this machine.
- `oaax-manager fetch runtime|toolchain <vendor>` downloads with resume and retries, verifies the pinned sha256, and extracts runtimes all-or-nothing with strict archive rules.
- Downloads are cut off with a clear error when the server is stalled or slower than 10 KB/s for 60 s (run the same command again to resume).
- The index is shipped inside the package and regenerated with `tools/gen_index.py`; `--check` reports artifacts that were added, removed or re-uploaded.
- Single-file `oaax-manager.pyz` and wheel built reproducibly by CI.
- Published on PyPI as `oaax-manager` (trusted publishing from the release's own wheel).
