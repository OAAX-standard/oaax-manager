# oaax-manager

Command-line tool to list and fetch OAAX **2.0** runtimes, conversion toolchains and conversion wheels from the OAAX artifact store.
Pure Python (standard library only), works on Linux, Windows and macOS.

## Install

Needs [uv](https://docs.astral.sh/uv/) (it also provides Python 3.9+ if you have none), except for the `.pyz`. No dependencies. Pick one:

| You want | Command |
| -------- | ------- |
| `oaax-manager` on your PATH, isolated | `uv tool install oaax-manager` |
| to run it once, installing nothing | `uvx oaax-manager list` |
| a single file, any Python 3.9+, no uv | `python oaax-manager.pyz list` (from the [Release](https://github.com/OAAX-standard/oaax-manager/releases)) |
| the wheel from the GitHub Release | `uv tool install ./oaax_manager-<version>-py3-none-any.whl` |
| to install from a clone or a tag | `uv tool install .` or `uv tool install git+https://github.com/OAAX-standard/oaax-manager@v<version>` |

- **Pin a version** for anything you script: `uv tool install oaax-manager==<version>` (or the tag `@v<version>`; without it a git install gives you the latest `main`). The artifact index is part of the release, so the same version always fetches the same bytes.
- **Upgrade** with `uv tool upgrade oaax-manager` and read the [CHANGELOG](https://github.com/OAAX-standard/oaax-manager/blob/main/CHANGELOG.md).
- **Verify a release asset**: `sha256sum -c SHA256SUMS` (the sums are also in the release notes).

## Use

Not sure what to type? Start with **`oaax-manager scan`**: it checks this machine and prints the commands to run for it. `oaax-manager list --summary` shows every vendor (one row each), and `fetch runtime` without a vendor fetches for the accelerator found here (else the CPU; it asks when several are usable). Errors end with a `Next:` line.

| Command | What it does |
| ------- | ------------ |
| `oaax-manager list [--kind K] [--vendor V] [--summary] [--json]` | everything available; `*` marks runtimes that fit this OS/CPU (several variants may match: choose with `--variant`) |
| `oaax-manager scan [VENDOR] [--json]` | which accelerators this machine has and whether a runtime can use them: [details below](#scan-this-machine) |
| `oaax-manager fetch runtime [<vendor>]` | picks this machine's OS/arch, extracts to `./runtime-<vendor>-<version>-<os>-<arch>[-<variant>]/` (the hidden `.oaax-manager.json` inside records what was extracted) |
| `oaax-manager fetch toolchain <vendor>` | saves `<name>-<version>.tar`; then `docker load -i <file>` |
| `oaax-manager fetch toolchain <vendor> --format wheel` | saves the Python conversion wheel under its published name (no Docker; e.g. `nvidia-trt`); `fetch toolchain` alone gives the Docker tar. Then `uv tool install <file>` |

```bash
oaax-manager list --kind toolchain --vendor intel
oaax-manager fetch runtime nvidia-ort --variant cuda12      # several builds exist: you must choose (the error lists them)
oaax-manager fetch runtime cpu --os linux --arch aarch64 -o ./runtimes
oaax-manager fetch runtime cpu --artifact-version 2.0.0     # fails if this release does not hold that version
oaax-manager fetch toolchain intel -o ./toolchains
oaax-manager fetch toolchain nvidia-trt --format wheel -o ./wheels   # Docker-free TensorRT conversion
```

An existing runtime directory is never overwritten: delete it to fetch again.
Running the same command again **re-checks** its files against the sha256 and permissions recorded at extraction, and fails, naming the file, if one is missing or changed (files you added are not checked).

## Scan this machine

`oaax-manager scan` answers "which chips do I have, and can an OAAX runtime use them?" for the CPU, Intel, NVIDIA (ONNX Runtime and TensorRT, including Jetson and DGX Spark), Hailo and DeepX, on Linux and Windows. For each chip it lists what it found and what it checked (driver, OS, glibc, libraries, versions), the first thing to fix if something fails, and the `fetch` command to run:

```text
Hailo   READY       4x Hailo-8 (PCIe)
    [ok] driver: hailo_pci 4.20.0
    [ok] HailoRT: 4.20.0
    -> oaax-manager fetch runtime hailo --variant hailort4.20.0
NVIDIA  NOT USABLE  NVIDIA GPU (PCI 10de:24b0)
    [!!] driver: driver/library version mismatch: the kernel module is 580.178.04, the user library 595.99. Reboot; ...
```

- **`--variant auto`**: `oaax-manager fetch runtime nvidia-ort --variant auto` fetches the build the scan recommends and says which. Without it, `fetch` never guesses between variants. `auto` refuses, with the reason, when the runtime cannot be used here, and cannot be combined with `--os`/`--arch`.
- **DEEPX toolchain**: a model loads only in a DX-RT at least as new as the compiler that made it, so there is one toolchain per DX-RT version and `fetch toolchain deepx` asks which: `--variant dxrt3.3.2` (2.0.0) or `--variant dxrt3.5.0` (2.1.1). `scan` prints the one that matches the DX-RT of this machine; converting elsewhere, pick the DX-RT of the machine that will run the model.
- **Scripts**: `scan --json`; `scan V` exits 1 when `V` cannot be used here.
- **Read-only**: it reads `/sys`, `/proc`, `/etc/os-release`, `ldconfig -p`, and runs `nvidia-smi`, `hailortcli`, `dxrt-cli` and `modinfo` with a timeout, from an empty temporary directory. It needs no root, installs nothing and never loads a vendor library.
- **Rules** are the "Requirements" of each chip's page on [docs.oaax.org](https://docs.oaax.org). It tests what the docs list; a library installed where the loader does not look (`LD_LIBRARY_PATH` counts, other paths do not) shows as missing: choose `--variant` yourself then.
- **Not covered**: chips without an OAAX 2.0 runtime in the index (SiMa, MediaTek, ...), macOS, and a real model run (use [`oaax-conformance`](https://pypi.org/project/oaax-conformance/)).

## Use it from Python

Everything the command line does is available as a library (the CLI is built on it). The functions return values and print nothing:

```python
import oaax_manager as oaax
from oaax_manager import Format, Kind, Variant, Vendor

report = oaax.scan()                                              # which accelerators are here; report.to_dict() is the `scan --json` document
got = oaax.fetch(Kind.RUNTIME, Vendor.INTEL, "downloads")         # verified download; a runtime is extracted
got.runtime_library                                               # .../libRuntimeLibrary.so  (RuntimeLibrary.dll on Windows)
oaax.fetch(Kind.RUNTIME, Vendor.NVIDIA_ORT, "downloads", variant=Variant.AUTO)    # the build `scan` recommends here
artifact = oaax.resolve(Kind.TOOLCHAIN, Vendor.INTEL, format=Format.DOCKER_TAR)   # a dry run: which entry would be fetched
oaax.download(artifact, "downloads", progress=lambda done, total: ...)
```

| Function | Same as | Returns |
| -------- | ------- | ------- |
| `list_artifacts(kind=, vendor=)` | `list` | `list[Artifact]` |
| `resolve(kind, vendor, version=, variant=, os=, arch=, format=)` | the choices of `fetch`, without downloading | one `Artifact`, or `ResolveError` (with `.candidates`) |
| `download(artifact, output)` | the download half of `fetch`; any entry of `list_artifacts()` works | `Fetched` |
| `fetch(kind, vendor, output, ...)` | `fetch` (`resolve` + `download`) | `Fetched`: `.artifact`, `.path`, `.runtime_library` |
| `scan()` | `scan` | `Report` (never raises: `report.supported` is False on an OS it cannot scan). `report.usable_runtimes` lists the runtimes to fetch for this machine (accelerators first), each with `.vendor` and `.recommended` (its variant); `Vendor.INTEL.description` says what a vendor is for |
| `load_index(source=None, base_url=)` | `--index`, `--base-url` | `Index` (a list of `Artifact`); pass it, or a file path, as `index=` |

- **Same words as the command line**: `kind` and `vendor` come first, every other option is keyword-only and spelled like its flag (`--artifact-version` is `version=`). `variant="auto"` takes the build `scan()` recommends.
- **Enums first, strings accepted**: `Kind`, `Vendor`, `Format`, `OS`, `Arch` and `Variant` (only `Variant.AUTO`: variant ids are opaque) are the way to call it, and every field of an `Artifact` that has a member is that member (`artifact.kind is Kind.RUNTIME`). Each is a `str` (`Kind.RUNTIME == "runtime"`, JSON-safe), so plain strings work too. A value this version has no member for stays a plain string, so a newer index never breaks it, and a new member is an addition.
- **Silent**: progress goes to the `progress(done, total)` callback and to `logging.getLogger("oaax_manager")` (INFO); importing the library changes nothing in your process. `output` is required: a toolchain is gigabytes.
- **Errors** derive from `OaaxError`: `ResolveError`, `FetchError`, `IndexLoadError`.
- **Another store**: `load_index("index.json", base_url="http://127.0.0.1:8000")` (https, or http on localhost; `python -m http.server` serves a directory).

## Stability (0.x)

- **Public**: the names in `oaax_manager.__all__`, the documented commands, flags and [exit codes](#exit-codes), the `--json` documents (each has `"schema"`), and the `index.json` format (has `"schema"`).
- **Within a 0.N series** nothing public is renamed or removed and no default changes. A breaking change comes only in a new 0.N, is listed in the CHANGELOG, and the old spelling keeps working with a warning for one 0.N.
- **Results are read-only**: `Report`, `Chip`, `Runtime`, `Check`, `Rejection`, `Note`, `Artifact` and `Fetched` are frozen; their collections are tuples. `Check.status` and `Chip.status` are strings that may gain values.
- **These are additions, not breaks**: new versions, vendors, kinds, formats, OS and CPU values, variant ids, JSON keys, dataclass fields and keyword arguments. So ignore keys and values you do not know, never parse a variant id (copy it from `list`, or use `auto`), and never construct or unpack these results. Import from `oaax_manager` itself: its submodules (`_api`, `_index`, ...) are private.
- **Not covered**: the human-readable output, error texts, the folder layout inside `-o` (use the paths you are given), and the order of entries. The minimum Python version may rise in a 0.N release.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | done |
| 1 | `scan VENDOR`: that runtime cannot be used on this machine |
| 2 | wrong command line or request (also unsupported OS for `scan`) |
| 3 | no artifact matches (including an unknown vendor or kind in `list`, `scan` or `fetch`), or several do (the error says what to add) |
| 4 | download, verification or disk problem |
| 5 | the index cannot be read, or needs a newer oaax-manager |
| 130 | interrupted |

`list`, `scan` and `fetch` take `--json`: one object with `"schema"` and `"tool"` keys, "no variant" is always `null`, and progress goes to stderr.

## What it guarantees

**Integrity**
- Every download is verified against the sha256 pinned in the package's `index.json`. A mismatch is an error and nothing is extracted.
- A size that differs from the pinned one (a vendor re-upload) is reported as such: upgrade oaax-manager.
- The same command on the same release always fetches the same bytes; the index is part of the release and is never fetched at run time.

**Safe extraction**
- Runtimes are extracted all-or-nothing: into a temporary directory, renamed only on success. Disk space is checked before downloading.
- Archives are checked before extraction. The rules are strict on purpose and identical on every OS:
  - absolute paths and `..` are refused;
  - links must be relative and point down, and nothing is written through an archive link;
  - names that collide on Windows/macOS (case or Unicode variants, `CON`, `aux.*`, trailing dots/spaces, `:` or `\`) are refused.
- Exotic members (a hard link to a symbolic link) are extracted as the running Python's `tarfile` does, as a link or as a file; both are safe.
- A future vendor archive that breaks the rules fails with a clear message instead of extracting something ambiguous. If a legitimate archive needs it, relax the rule deliberately in `src/oaax_manager/_download.py`.

**Resilient downloads**
- Interrupted downloads resume (`*.part` file) and transient network errors are retried; run the same command again if it still fails.
- A link slower than 10 KB/s (averaged over 60 s) is reported once, not retried: the `.part` is kept for the next run.
- The `-o` directory may be a link to another disk. A toolchain `.tar` that is already downloaded and verified may be a link too; a link to anything else is replaced by the download, so point `-o` at the bigger disk instead.

**No surprises**
- **One version of each build per release.** A release of oaax-manager holds exactly one version of each runtime and toolchain (a vendor that needs two stacks, such as DeepX with DX-RT 3.3.x and 3.5.x, has one version per variant). The same command on the same release always fetches the same thing; a newer runtime needs a newer oaax-manager.
- It never picks between builds for you (CUDA version, HailoRT version): it lists the choices.
- `fetch toolchain` only downloads the tar. It does not touch Docker; run `docker load` yourself.
- A hidden `.<name>.lock` file stays next to each target: it stops two fetches of the same target running at once. Leave it, or delete it when no fetch is running.

## Limits

- **Interrupted extraction** (Ctrl-C, `kill -9`): run the same command again. A leftover `<dir>.extracting` folder is removed, and the verified archive is reused without downloading it again. Only a kill right after the final rename can leave a `runtime-*.tar.gz` behind: delete it yourself.
- **macOS:** no OAAX runtime is published for macOS yet, so `fetch runtime` says so. Toolchains are Docker images and work wherever Docker runs.
- **Vendor SDKs** that are behind a login are not handled.

## More

- [CONTRIBUTING.md](https://github.com/OAAX-standard/oaax-manager/blob/main/CONTRIBUTING.md): development, how the artifact index works, building and verifying release assets, releasing.
- [CHANGELOG.md](https://github.com/OAAX-standard/oaax-manager/blob/main/CHANGELOG.md), [SECURITY.md](https://github.com/OAAX-standard/oaax-manager/blob/main/SECURITY.md).

## License

Apache 2.0, see [LICENSE](https://github.com/OAAX-standard/oaax-manager/blob/main/LICENSE).
