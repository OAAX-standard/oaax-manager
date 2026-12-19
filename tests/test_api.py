"""The public Python API (`import oaax_manager`): it returns values, prints nothing, and the CLI is built on it."""

import pytest
from conftest import entry, make_tar

import oaax_manager
from oaax_manager import api, cli
from oaax_manager.index import load_index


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
        entry(root, "tc/tool.tar", kind="toolchain", os="any", arch="any"),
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
    for fn in (oaax_manager.find, oaax_manager.fetch, oaax_manager.artifacts, oaax_manager.scan_machine, oaax_manager.runtime_library):
        assert fn.__doc__


def test_every_error_is_an_oaax_error():
    for exc in (oaax_manager.ResolveError, oaax_manager.FetchError, cli.UserError):
        assert issubclass(exc, oaax_manager.OaaxError)


def test_artifacts_filters_and_orders(store):
    assert [a.vendor for a in api.artifacts(store, kind="runtime")] == ["cpu", "nvidia", "nvidia"]
    assert [a.variant for a in api.artifacts(store, vendor="nvidia")] == ["cuda11", "cuda12"]
    assert api.artifacts(store, vendor="nope") == []


def test_find_picks_one_or_explains(store):
    assert api.find("runtime", "cpu", index=store).vendor == "cpu"
    assert api.find("runtime", "nvidia", variant="cuda12", index=store).variant == "cuda12"
    with pytest.raises(oaax_manager.ResolveError, match="choose one with --variant"):
        api.find("runtime", "nvidia", index=store)
    with pytest.raises(oaax_manager.ResolveError, match="Available"):
        api.find("runtime", "nope", index=store)
    with pytest.raises(oaax_manager.ResolveError, match="only apply to runtimes"):
        api.find("toolchain", "cpu", os="linux", index=store)


def test_find_uses_the_given_platform(store):
    with pytest.raises(oaax_manager.ResolveError, match="no cpu runtime for windows-x86_64"):
        api.find("runtime", "cpu", os="windows", index=store)


def test_fetch_is_silent_and_returns_paths(store, tmp_path, capsys):
    runtime = api.fetch(api.find("runtime", "cpu", index=store), tmp_path)
    toolchain = api.fetch(api.find("toolchain", "cpu", index=store), tmp_path)
    assert capsys.readouterr() == ("", "")  # no print, no progress bar
    assert runtime.is_dir() and (runtime / "dep.so").read_bytes() == b"dep"
    assert toolchain.is_file() and toolchain.parent == tmp_path
    assert api.runtime_library(runtime) == runtime / "libRuntimeLibrary.so"
    assert api.runtime_library(tmp_path / "nothing-here") is None


def test_fetch_reports_to_the_log_and_repeating_is_cheap(store, tmp_path):
    lines = []
    artifact = api.find("runtime", "cpu", index=store)
    first = api.fetch(artifact, tmp_path, log=lines.append)
    again = api.fetch(artifact, tmp_path, log=lines.append)
    assert first == again
    assert any("Verified and extracted" in l for l in lines) and any("already fetched" in l for l in lines)


def test_fetch_force_is_for_files_only(store, tmp_path):
    with pytest.raises(oaax_manager.FetchError, match="--force only applies"):
        api.fetch(api.find("runtime", "cpu", index=store), tmp_path, force=True)
    tool = api.find("toolchain", "cpu", index=store)
    api.fetch(tool, tmp_path)
    assert api.fetch(tool, tmp_path, force=True).is_file()


def test_load_index_takes_another_store_address(server, make_index):
    root, _ = server
    (root / "x.tar.gz").write_bytes(b"x")
    path = make_index([entry(root, "x.tar.gz")])
    assert load_index(path, base_url="http://127.0.0.1:9/store/")[0].url == "http://127.0.0.1:9/store/x.tar.gz"
    with pytest.raises(oaax_manager.index.IndexError_, match="https"):
        load_index(path, base_url="http://example.com/store")


def test_scan_machine_returns_a_report(monkeypatch, store):
    from test_scan import Fake  # the scan tests' fake machine

    monkeypatch.setattr(api, "System", lambda: Fake())
    report = api.scan_machine(store)
    assert isinstance(report, oaax_manager.Report)
    assert report.to_dict()["chips"]


def test_cli_is_a_layer_over_the_api(store_path, tmp_path, monkeypatch, capsys):
    """`fetch` must go through api.find / api.fetch: nothing the CLI does is out of the library's reach."""
    calls = []
    real_fetch, real_find = api.fetch, api.find
    monkeypatch.setattr(cli, "fetch", lambda *a, **k: (calls.append("fetch"), real_fetch(*a, **k))[1])
    monkeypatch.setattr(cli, "find", lambda *a, **k: (calls.append("find"), real_find(*a, **k))[1])
    assert cli.main(["--index", str(store_path), "fetch", "runtime", "cpu", "-o", str(tmp_path / "out")]) == 0
    assert calls == ["find", "fetch"]
    assert "Runtime library:" in capsys.readouterr().out
