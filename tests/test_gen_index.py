"""The index generator turns a real `s3cmd ls --recursive` listing (tests/data) into index entries."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import gen_index  # noqa: E402

DATA = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def catalog():
    text = "\n".join(p.read_text() for p in sorted(DATA.glob("listing-*.txt")))
    return gen_index.catalog_from_listing(text)


def find(catalog, **fields):
    hits = [i for i in catalog if all(i[k] == v for k, v in fields.items())]
    assert len(hits) == 1, hits
    return hits[0]


def test_every_archive_and_the_conversion_wheel_are_classified(catalog, capsys):
    assert len(catalog) == 44
    assert [i.get("format") for i in catalog].count("wheel") == 1
    assert capsys.readouterr().err == ""


def test_the_wheel_pairs_with_its_toolchain(catalog):
    wheel = find(catalog, kind="toolchain", format="wheel")
    assert (wheel["vendor"], wheel["version"], wheel["os"], wheel["arch"]) == ("nvidia-trt", "2.0.0", "any", "any")
    assert wheel["key"].endswith("/oaax_nvidia_tensorrt_conversion-2.0.0-py3-none-any.whl")


def test_a_wheel_whose_version_differs_from_its_folder_is_skipped():
    key = "conversion-toolchain/2.0.0/NVIDIA/oaax_nvidia_tensorrt_conversion-1.0.0-py3-none-any.whl"
    assert gen_index.classify(key, 1) is None


def test_identities_are_unique(catalog):
    ids = [(i["kind"], i["vendor"], i["version"], i["os"], i["arch"], i["variant"], i.get("format")) for i in catalog]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("fields, variant", [
    (dict(vendor="cpu", os="linux", arch="aarch64"), None),
    (dict(vendor="hailo", arch="x86_64"), "hailort4.20.0"),
    (dict(vendor="deepx", arch="aarch64", variant="ubuntu24.04-dxrt3.3.2"), "ubuntu24.04-dxrt3.3.2"),
    (dict(vendor="nvidia-ort", os="windows", variant="cuda12"), "cuda12"),
    (dict(vendor="nvidia-ort", arch="aarch64", variant="jetson-cuda12"), "jetson-cuda12"),
    (dict(vendor="nvidia-ort", arch="aarch64", variant="sbsa-cuda13"), "sbsa-cuda13"),
    (dict(vendor="nvidia-trt", arch="x86_64", variant="ubuntu22.04-trt11-cuda13"), "ubuntu22.04-trt11-cuda13"),
])
def test_runtime_variants(catalog, fields, variant):
    if "variant" not in fields and variant:
        fields = {**fields, "variant": variant}
    assert find(catalog, kind="runtime", **fields)["variant"] == variant


def test_nvidia_toolchains_pair_with_their_runtimes(catalog):
    assert find(catalog, kind="toolchain", format="docker-tar", vendor="nvidia-ort")["key"].endswith("oaax-nvidia-onnxruntime-toolchain.tar")
    assert find(catalog, kind="toolchain", format="docker-tar", vendor="nvidia-trt")["key"].endswith("oaax-nvidia-tensorrt-toolchain.tar")


def test_sizes_come_from_the_listing(catalog):
    assert find(catalog, kind="toolchain", vendor="deepx")["size"] == 6123229696


def test_a_non_archive_or_unknown_layout_is_skipped_not_guessed():
    assert gen_index.classify("runtimes/2.0.0/CPU/x86_64/Ubuntu/readme.txt", 1) is None
    assert gen_index.classify("runtimes/2.0.0/CPU/riscv/FreeBSD/library.tar.gz", 1) is None
    assert gen_index.parse_listing("garbage\n2026-10-24 11:26  12  s3://oaax/a/b.tar") == [("a/b.tar", 12)]


def test_colliding_keys_abort():
    text = "2026-10-24 11:26 1 s3://oaax/runtimes/2.0.0/CPU/x86_64/Ubuntu/library.tar.gz\n" \
           "2026-10-24 11:26 1 s3://oaax/runtimes/2.0.0/CPU/x86_64/Ubuntu/library-.tar.gz\n"
    with pytest.raises(SystemExit):
        gen_index.catalog_from_listing(text)


def test_a_new_version_replaces_the_same_build_of_the_old_one():
    """One version per build: the index is never a set of versions to choose from."""
    mk = lambda v, **kw: {"kind": "runtime", "vendor": "intel", "version": v, "os": "linux", "arch": "x86_64", "variant": None, "key": f"{v}/{kw.get('k', 'a')}", **kw}  # noqa: E731
    previous = [mk("2.0.0"), mk("2.0.0", k="b", vendor="cpu"), mk("2.0.0", k="d", vendor="deepx", variant="dxrt3.3.2")]
    merged = gen_index.merge(previous, [mk("2.0.3"), mk("2.1.1", k="e", vendor="deepx", variant="dxrt3.5.0")], "2.0.3")
    assert sorted((a["vendor"], a["version"], a.get("variant")) for a in merged) == [
        ("cpu", "2.0.0", None), ("deepx", "2.0.0", "dxrt3.3.2"), ("deepx", "2.1.1", "dxrt3.5.0"), ("intel", "2.0.3", None)]


def test_reindexing_an_old_version_does_not_downgrade_a_newer_build():
    """#25 + the one-version policy: the default `--version 2.0.0` run must leave Intel 2.0.3 alone."""
    mk = lambda v, **kw: {"kind": "runtime", "vendor": "intel", "version": v, "os": "linux", "arch": "x86_64", "variant": None, "key": v, **kw}  # noqa: E731
    previous = [mk("2.0.3"), mk("2.0.0", vendor="cpu")]
    fresh = gen_index.not_superseded([mk("2.0.0"), mk("2.0.0", vendor="cpu")], previous, "2.0.0")
    assert [a["vendor"] for a in fresh] == ["cpu"]
    merged = gen_index.merge(previous, fresh, "2.0.0")
    assert sorted((a["vendor"], a["version"]) for a in merged) == [("cpu", "2.0.0"), ("intel", "2.0.3")]


def test_a_deepx_toolchain_takes_the_dxrt_version_of_its_runtimes():
    items = gen_index.catalog_from_listing("".join(f"2026-01-01 00:00 1 s3://oaax/{key}\n" for key in (
        "runtimes/2.0.0/DEEPX/x86_64/Ubuntu/22.04/library-dxrt-v3.3.2.tar.gz", "conversion-toolchain/2.0.0/DEEPX/oaax-deepx-toolchain.tar",
        "runtimes/2.0.0/CPU/x86_64/Ubuntu/library.tar.gz", "conversion-toolchain/2.0.0/CPU/oaax-cpu-toolchain.tar")))
    assert {i["vendor"]: i["variant"] for i in items if i["kind"] == "toolchain"} == {"deepx": "dxrt3.3.2", "cpu": None}
