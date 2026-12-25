"""The public Python API (`import oaax_manager`): it returns values, prints nothing, and the CLI is built on it."""

import pytest
from conftest import entry, make_tar

import oaax_manager
from oaax_manager import _api as api, _cli as cli
from oaax_manager._index import load_index


@pytest.fixture
def store_path(server, make_index):
    """A runtime (2 files), a toolchain and two cuda variants of another vendor, served from localhost."""
    root, _ = server
    (root / "rt").mkdir()
    make_tar(root / "rt/library.tar.gz", {"libRuntimeLibrary.so": b"so", "dep.so": b"dep"})
    (root / "tc").mkdir()
    (root / "tc/tool.tar").write_bytes(b"docker-image" * 100)
    for c in (11, 12):
        make_tar(root / f"rt/cuda{c}.tar.gz", {"libRuntimeLibrary.so": bytes([c])})
    path = make_index([
        entry(root, "rt/library.tar.gz"),
        entry(root, "tc/tool.tar", kind="toolchain", os="any", arch="any", format="docker-tar"),
        entry(root, "rt/cuda11.tar.gz", vendor="nvidia", variant="cuda11"),
        entry(root, "rt/cuda12.tar.gz", vendor="nvidia", variant="cuda12"),
    ])
    return path


@pytest.fixture
def store(store_path):
    return load_index(store_path)


@pytest.fixture(autouse=True)
def linux_x86(monkeypatch):
    monkeypatch.setattr(api, "host_platform", lambda: ("linux", "x86_64"))


def test_public_names_exist_and_are_documented():
    for name in oaax_manager.__all__:
        assert hasattr(oaax_manager, name), name
    for fn in (oaax_manager.resolve, oaax_manager.fetch, oaax_manager.download, oaax_manager.list_artifacts, oaax_manager.scan,
               oaax_manager.load_index):
        assert fn.__doc__


def test_every_error_is_an_oaax_error():
    for exc in (oaax_manager.ResolveError, oaax_manager.FetchError, oaax_manager.IndexLoadError, cli.UserError):
        assert issubclass(exc, oaax_manager.OaaxError)


def test_list_artifacts_filters_and_orders(store):
    assert [a.vendor for a in api.list_artifacts(kind="runtime", index=store)] == ["cpu", "nvidia", "nvidia"]
    assert [a.variant for a in api.list_artifacts(vendor="nvidia", index=store)] == ["cuda11", "cuda12"]
    assert api.list_artifacts(vendor="nope", index=store) == []
    assert len(api.list_artifacts(kind=oaax_manager.Kind.TOOLCHAIN, index=store)) == 1  # an enum or a string


def test_resolve_picks_one_or_explains(store):
    assert api.resolve("runtime", "cpu", index=store).vendor == "cpu"
    assert api.resolve("runtime", "nvidia", variant="cuda12", index=store).variant == "cuda12"
    with pytest.raises(oaax_manager.ResolveError, match="choose one with --variant") as several:
        api.resolve("runtime", "nvidia", index=store)
    assert [a.variant for a in several.value.candidates] == ["cuda11", "cuda12"]
    with pytest.raises(oaax_manager.ResolveError, match="Available"):
        api.resolve("runtime", "nope", index=store)
    with pytest.raises(oaax_manager.ResolveError, match="unknown kind"):
        api.resolve("bindings", "cpu", index=store)
    with pytest.raises(oaax_manager.ResolveError, match="only apply to runtimes"):
        api.resolve("toolchain", "cpu", os="linux", index=store)


def test_enums_and_strings_are_interchangeable(store):
    from oaax_manager import OS, Arch, Kind, Variant, Vendor

    assert Kind.RUNTIME == "runtime" and str(OS.LINUX) == "linux" and {"x86_64": 1}[Arch.X86_64] == 1
    by_enum = api.resolve(Kind.RUNTIME, Vendor.CPU, os=OS.LINUX, arch=Arch.X86_64, index=store)
    assert by_enum == api.resolve("runtime", "cpu", os="linux", arch="x86_64", index=store)
    # known values come back as members (compare with `is`), so callers never need to spell a string
    assert by_enum.kind is Kind.RUNTIME and by_enum.vendor is Vendor.CPU and by_enum.os is OS.LINUX and by_enum.arch is Arch.X86_64
    assert api.resolve(Kind.RUNTIME, "nvidia", variant="cuda12", index=store).vendor == "nvidia"  # unknown vendor: plain str
    assert Variant.AUTO == "auto" and [a.vendor for a in api.list_artifacts(vendor=Vendor.CPU, index=store)] == [Vendor.CPU, Vendor.CPU]
    import json

    assert json.loads(json.dumps(by_enum.kind)) == "runtime"


def test_resolve_uses_the_given_platform(store):
    with pytest.raises(oaax_manager.ResolveError, match="no cpu runtime for windows-x86_64"):
        api.resolve("runtime", "cpu", os="windows", index=store)


def test_a_version_is_exact_and_the_default_is_the_newest(server, make_index):
    root, _ = server
    for v in ("2.0.0", "2.1.0"):
        (root / f"{v}.tar").write_bytes(v.encode() * 10)
    index = load_index(make_index([entry(root, f"{v}.tar", kind="toolchain", os="any", arch="any", version=v) for v in ("2.0.0", "2.1.0")]))
    pick = lambda v=None: api.resolve("toolchain", "cpu", version=v, index=index).version  # noqa: E731
    assert (pick(), pick("2.0.0")) == ("2.1.0", "2.0.0")
    for bad in ("2", "2.0", "3.0.0"):
        with pytest.raises(oaax_manager.ResolveError, match="Versions available"):
            pick(bad)


def test_a_toolchain_defaults_to_the_docker_tar_and_other_formats_are_chosen(server, make_index):
    """A second format must never change what an existing `fetch toolchain V` command gets."""
    root, _ = server
    (root / "a.tar").write_bytes(b"a")
    (root / "b.whl").write_bytes(b"b")
    index = load_index(make_index([entry(root, "a.tar", kind="toolchain", os="any", arch="any", format="docker-tar"),
                                   entry(root, "b.whl", kind="toolchain", os="any", arch="any", format="wheel")]))
    assert api.resolve("toolchain", "cpu", index=index).key == "a.tar"
    assert api.resolve("toolchain", "cpu", format=oaax_manager.Format.WHEEL, index=index).key == "b.whl"
    with pytest.raises(oaax_manager.ResolveError, match="Formats available: docker-tar, wheel"):
        api.resolve("toolchain", "cpu", format="zip", index=index)


def test_a_platform_build_next_to_any_builds_hides_nothing_and_guesses_nothing(server, make_index):
    root, _ = server
    for n in ("a.tar", "b.whl", "c.whl"):
        (root / n).write_bytes(n.encode())
    index = load_index(make_index([
        entry(root, "a.tar", kind="toolchain", os="any", arch="any", format="docker-tar", vendor="acme"),
        entry(root, "b.whl", kind="toolchain", os="any", arch="any", format="wheel", vendor="acme"),
        entry(root, "c.whl", kind="toolchain", os="linux", arch="x86_64", format="wheel", vendor="acme")]))
    assert api.resolve("toolchain", "acme", format="docker-tar", index=index).key == "a.tar"
    assert api.resolve("toolchain", "acme", index=index).key == "a.tar"
    with pytest.raises(oaax_manager.ResolveError, match="several builds match"):
        api.resolve("toolchain", "acme", format="wheel", index=index)  # any-wheel and linux-wheel: the caller chooses os/arch


def test_a_format_this_version_cannot_extract_does_not_hide_the_newest_it_can(server, make_index):
    root, _ = server
    for n in ("a.tar.gz", "b.zip"):
        (root / n).write_bytes(n.encode())
    index = load_index(make_index([entry(root, "a.tar.gz", version="20.0.0"), entry(root, "b.zip", version="21.0.0", format="zip")]))
    assert api.resolve("runtime", "cpu", index=index).version == "20.0.0"


def test_builds_of_one_version_get_different_file_names(server, make_index):
    root, _ = server
    for n in ("x86.tar.gz", "arm.tar.gz"):
        (root / n).write_bytes(n.encode())
    a, b = load_index(make_index([entry(root, "x86.tar.gz", kind="bindings", arch="x86_64"), entry(root, "arm.tar.gz", kind="bindings", arch="aarch64")]))
    assert api.local_filename(a) != api.local_filename(b) and api.local_filename(a).endswith(".tar.gz")


def test_global_options_work_after_the_subcommand_too(store_path, capsys):
    assert cli.main(["list", "--index", str(store_path)]) == 0
    assert cli.main(["list", "--index", "https://example.com/index.json"]) == 5  # a URL is a clear error, not a mangled path
    capsys.readouterr()


def test_the_cli_leaves_the_library_logger_as_it_found_it(store_path, capsys):
    import logging

    before = logging.getLogger("oaax_manager").level
    cli.main(["--index", str(store_path), "list"])
    assert logging.getLogger("oaax_manager").level == before and not logging.getLogger("oaax_manager").handlers
    capsys.readouterr()


def test_fetch_is_silent_and_returns_a_result(store, tmp_path, capsys):
    runtime = api.fetch("runtime", "cpu", tmp_path, index=store)
    toolchain = api.fetch("toolchain", "cpu", tmp_path, index=store)
    assert capsys.readouterr() == ("", "")  # no print, no progress bar
    assert runtime.path.is_dir() and (runtime.path / "dep.so").read_bytes() == b"dep"
    assert runtime.runtime_library == runtime.path / "libRuntimeLibrary.so"
    assert toolchain.path.is_file() and toolchain.path.parent == tmp_path.absolute() and toolchain.runtime_library is None
    assert toolchain.artifact.vendor == "cpu" and runtime.path.is_absolute()


def test_fetch_reports_to_the_logger_and_the_progress_callback(store, tmp_path, caplog):
    seen = []
    with caplog.at_level("INFO", logger="oaax_manager"):
        first = api.fetch("runtime", "cpu", tmp_path, progress=lambda done, total: seen.append((done, total)), index=store)
        again = api.fetch("runtime", "cpu", tmp_path, index=store)
    assert first == again and seen and seen[-1][0] == seen[-1][1]
    text = caplog.text
    assert "Verified and extracted" in text and "already fetched" in text


def test_download_takes_an_artifact_from_the_list(store, tmp_path):
    """Every entry of list_artifacts() can be downloaded as it is (a lockfile replays them): toolchains too."""
    for artifact in api.list_artifacts(index=store):
        if artifact.vendor == "cpu":
            assert api.download(artifact, tmp_path).path.exists()


def test_fetch_force_is_for_files_only(store, tmp_path):
    with pytest.raises(oaax_manager.FetchError, match="--force only applies"):
        api.fetch("runtime", "cpu", tmp_path, force=True, index=store)
    api.fetch("toolchain", "cpu", tmp_path, index=store)
    assert api.fetch("toolchain", "cpu", tmp_path, force=True, index=store).path.is_file()


def test_an_unwritable_output_is_a_fetch_error(store, tmp_path):
    (tmp_path / "file").write_text("x")
    with pytest.raises(oaax_manager.FetchError):
        api.fetch("toolchain", "cpu", tmp_path / "file" / "sub", index=store)


def test_load_index_takes_another_store_address(server, make_index):
    root, _ = server
    (root / "x.tar.gz").write_bytes(b"x")
    path = make_index([entry(root, "x.tar.gz")])
    index = load_index(path, base_url="http://127.0.0.1:9/store/")
    assert index[0].url == "http://127.0.0.1:9/store/x.tar.gz" and index.source == str(path) and index.schema == 1
    with pytest.raises(oaax_manager.IndexLoadError, match="https"):
        load_index(path, base_url="http://example.com/store")


def test_every_index_argument_accepts_a_path_or_an_index(server, make_index):
    root, _ = server
    (root / "x.tar.gz").write_bytes(b"x")
    path = make_index([entry(root, "x.tar.gz")])
    assert api.list_artifacts(index=path) == api.list_artifacts(index=str(path)) == api.list_artifacts(index=load_index(path))


def test_a_newer_index_is_read_as_far_as_it_is_understood(server, make_index):
    """B1: a new kind, OS, architecture or format in the index must not break an older oaax-manager."""
    root, _ = server
    (root / "x.tar.gz").write_bytes(b"x")
    path = make_index([entry(root, "x.tar.gz", kind="bindings", os="android", arch="riscv64", format="zip-of-wheels", chip="x")])
    (art,) = load_index(path)
    assert (art.kind, art.os, art.arch, art.format) == ("bindings", "android", "riscv64", "zip-of-wheels")
    assert type(art.kind) is str and type(art.os) is str  # no member for them in this version: plain strings, not an error
    assert api.resolve("bindings", "cpu", os="android", arch="riscv64", index=path)  # selectable without a release of the manager


def test_a_newer_index_format_asks_for_an_upgrade(server, make_index, tmp_path):
    import json

    path = make_index([])
    data = json.loads(path.read_text())
    data["schema"] = 2
    path.write_text(json.dumps(data))
    with pytest.raises(oaax_manager.IndexLoadError, match="upgrade oaax-manager"):
        load_index(path)


def test_importing_the_library_leaves_urllib_alone():
    import urllib.request

    assert urllib.request._opener is None or type(urllib.request._opener).__name__ == "OpenerDirector"
    from oaax_manager import _download as download

    assert not any(isinstance(h, download._HttpsOnlyRedirects) for h in getattr(urllib.request._opener, "handlers", []))


def test_scan_returns_a_report(monkeypatch, store):
    from test_scan import Fake  # the scan tests' fake machine

    monkeypatch.setattr(api, "System", lambda: Fake())
    report = api.scan(index=store)
    assert isinstance(report, oaax_manager.Report) and report.supported
    assert report.to_dict()["chips"] and all(isinstance(r, oaax_manager.Runtime) for r in report.runtimes)
    assert [r.ready for r in report.runtimes if r.vendor == "cpu"] == [True]


def test_scan_never_raises_for_an_unsupported_os(monkeypatch, store):
    from test_scan import Fake

    monkeypatch.setattr(api, "System", lambda: Fake(os="macos"))
    report = api.scan(index=store)
    assert not report.supported and "Linux and Windows" in report.reason and report.runtimes == ()


def test_cli_is_a_layer_over_the_api(store_path, tmp_path, monkeypatch, capsys):
    """`fetch` must go through api.resolve / api.download: nothing the CLI does is out of the library's reach."""
    calls = []
    real_download, real_resolve = api.download, api.resolve
    monkeypatch.setattr(cli, "download", lambda *a, **k: (calls.append("download"), real_download(*a, **k))[1])
    monkeypatch.setattr(cli, "resolve", lambda *a, **k: (calls.append("resolve"), real_resolve(*a, **k))[1])
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "cpu", "-o", str(tmp_path / "out")]) == 0
    assert calls == ["resolve", "download"]
    assert "Runtime library:" in capsys.readouterr().out


def test_exit_codes_tell_the_failures_apart(store_path, tmp_path, capsys):
    main = lambda *a: cli.main(["--index", str(store_path), *a])  # noqa: E731
    assert main("fetch", "runtime", "nope", "-o", str(tmp_path)) == 3  # nothing matches
    assert main("fetch", "runtime", "nvidia", "-o", str(tmp_path)) == 3  # several match
    assert main("list", "--vendor", "nope") == 3  # the index holds no such thing
    with pytest.raises(SystemExit) as usage:
        main("fetch")  # the kind is required
    assert usage.value.code == 2  # argparse
    assert cli.main(["--index", str(tmp_path / "missing.json"), "list"]) == 5
    capsys.readouterr()


def test_json_outputs_are_objects_with_a_schema_marker(store_path, tmp_path, capsys):
    import json

    assert cli.main(["--index", str(store_path), "list", "--json"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["schema"] == 1 and listing["tool"] == oaax_manager.__version__ and listing["artifacts"][0]["vendor"]
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "cpu", "-o", str(tmp_path), "--json"]) == 0
    out = capsys.readouterr().out
    fetched = json.loads(out)  # progress and log lines went to stderr: stdout is only the document
    assert fetched["schema"] == 1 and fetched["runtime_library"].endswith("libRuntimeLibrary.so") and fetched["artifact"]["vendor"] == "cpu"


def test_abbreviated_flags_are_refused(store_path, tmp_path, capsys):
    """A new flag must never change what an abbreviation means in somebody's script."""
    with pytest.raises(SystemExit):
        cli.main(["--index", str(store_path), "fetch", "runtime", "cpu", "--var", "x", "-o", str(tmp_path)])
    capsys.readouterr()


# --- helping the user find the arguments for their own machine ---------------------------------------------

def _machine(monkeypatch, **kw):
    from test_scan import BASE_LIBS, Fake

    fake = Fake(**{"libs": BASE_LIBS, **kw})
    monkeypatch.setattr(api, "System", lambda: fake)
    monkeypatch.setattr(api, "host_platform", lambda: (fake.os, fake.arch))
    monkeypatch.setattr(cli, "host_platform", lambda: (fake.os, fake.arch))
    return fake


def test_a_report_says_which_runtimes_to_fetch_accelerators_first(monkeypatch, store):
    from test_scan import A4000, CUDA13, BASE_LIBS, gpu

    _machine(monkeypatch, pci=A4000, cmds=gpu(), libs=BASE_LIBS + CUDA13)
    rec = api.scan(index=store).usable_runtimes
    assert [r.vendor for r in rec][-1] == "cpu" and all(r.ready for r in rec)
    _machine(monkeypatch)
    assert [r.vendor for r in api.scan(index=store).usable_runtimes] == ["cpu"]


def test_vendor_descriptions(store):
    from oaax_manager import Vendor

    assert all(v.description for v in Vendor) and Vendor.INTEL.description


def test_fetch_without_a_vendor_uses_the_cpu_when_there_is_no_accelerator(store_path, tmp_path, monkeypatch, capsys):
    _machine(monkeypatch)
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "-o", str(tmp_path)]) == 0
    assert "using cpu" in capsys.readouterr().out and (tmp_path / "runtime-cpu-2.0.0-linux-x86_64").is_dir()


def test_fetch_without_a_vendor_asks_when_it_cannot_tell(store_path, tmp_path, monkeypatch, capsys):
    _machine(monkeypatch, os="macos")
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "-o", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "name a vendor" in err and "Next:" in err


def test_errors_say_what_to_run_next(store_path, tmp_path, capsys):
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "nope", "-o", str(tmp_path)]) == 3
    assert "Next: `oaax-manager scan`" in capsys.readouterr().err


def test_list_summary_has_one_row_per_vendor(store_path, capsys):
    import json

    assert cli.main(["--index", str(store_path), "list", "--summary"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split()[:2] == ["VENDOR", "FOR"] and len([l for l in out.splitlines() if l.startswith(("cpu", "nvidia"))]) == 2
    assert cli.main(["--index", str(store_path), "list", "--summary", "--json"]) == 0
    assert {v["vendor"] for v in json.loads(capsys.readouterr().out)["vendors"]} == {"cpu", "nvidia"}


def test_scan_ends_with_how_to_convert_a_model(store_path, monkeypatch, capsys):
    _machine(monkeypatch)
    assert cli.main(["--index", str(store_path), "scan"]) == 0
    assert "oaax-manager fetch toolchain cpu" in capsys.readouterr().out


def test_the_bare_command_says_what_to_do(capsys):
    assert cli.main([]) == 0
    assert "start with `oaax-manager scan`" in " ".join(capsys.readouterr().out.split())


def test_help_names_the_vendors_of_this_release(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "vendors in this release: cpu, deepx, hailo, intel, nvidia-ort, nvidia-trt" in " ".join(capsys.readouterr().out.split())


def test_scan_results_are_frozen_and_hold_no_mutable_containers():
    """A released shape is a contract: readers cannot change a result, and every part is a named record that can grow fields."""
    import dataclasses

    report = oaax_manager.scan()
    values = [report, *report.chips, *report.runtimes]
    values += [c for chip in report.chips for c in chip.checks] + [x for r in report.runtimes for x in (*r.rejected, *r.notes)]
    for value in values:
        assert value.__dataclass_params__.frozen
        assert not any(isinstance(getattr(value, f.name), (list, dict, set)) for f in dataclasses.fields(value))
    hash(report)


def test_every_module_but_the_package_is_private():
    import pkgutil

    assert [m.name for m in pkgutil.iter_modules(oaax_manager.__path__) if not m.name.startswith("_")] == []


@pytest.mark.parametrize("argv", [
    ["list", "--vendor", "nope"], ["list", "--vendor", "nope", "--json"], ["list", "--kind", "nope", "--summary"],
    ["scan", "nope"], ["fetch", "runtime", "nope"],
])
def test_something_the_index_does_not_hold_is_always_exit_3(argv, capsys):
    assert cli.main(argv) == 3


def test_deepx_toolchain_is_chosen_per_dxrt_version():
    """A model loads only in a DX-RT at least as new as its compiler's: the newer toolchain must not be picked silently."""
    with pytest.raises(oaax_manager.ResolveError, match="dxrt3.3.2, dxrt3.5.0"):
        oaax_manager.resolve("toolchain", "deepx")
    assert oaax_manager.resolve("toolchain", "deepx", variant="dxrt3.3.2").version == "2.0.0"
    assert oaax_manager.resolve("toolchain", "deepx", variant="dxrt3.5.0").version == "2.1.1"
    index = oaax_manager.load_index()
    for runtime in (a for a in index if a.vendor == "deepx" and a.kind == "runtime" and a.os == "linux"):
        match = api.toolchain_variant(index, "deepx", runtime.variant)
        assert match and runtime.variant.endswith(match) and oaax_manager.resolve("toolchain", "deepx", variant=match).version == runtime.version
