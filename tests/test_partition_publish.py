import json
from pathlib import Path

import pytest

from bmatrix import partition_publish as pp
from bmatrix import partition_monitor as pm


def setup_case(tmp_path):
    source = tmp_path / "original"
    work = tmp_path / "workspace"
    work.mkdir()
    inputs = {}
    for group, names in {"VBAL": ["mpas_sampling.nc", "mpas_vbal.nc"],
                         "NICAS": ["mpas_nicas.nc"],
                         "HDIAG": ["mpas.stddev.nc"]}.items():
        (source / group).mkdir(parents=True)
        for name in names:
            (source / group / name).write_bytes(name.encode())
        if group != "HDIAG":
            inputs[group] = [str(source / group / n) for n in names]
    manifest = {"mesh": "test", "ranks": 2, "vbal_prefix": "mpas",
                "nicas_prefix": "mpas", "nicas_grids": True,
                "partition_sha256": "test-sha", "inputs": inputs,
                "stddev": str(source / "HDIAG/mpas.stddev.nc")}
    (work / "partition-manifest.json").write_text(json.dumps(manifest))
    (work / "job_id.txt").write_text("123.pbs-ha")
    for src, dst in pp.publication_plan(work, manifest, source):
        if work in src.parents:
            src.parent.mkdir(exist_ok=True)
            src.write_bytes(src.name.encode())
    return source, work, manifest


def test_publish_original_and_idempotent(tmp_path, monkeypatch):
    source, work, manifest = setup_case(tmp_path)
    monkeypatch.setattr(pp, "validate", lambda _: None)
    old = source / "VBAL/mpas_vbal_local_000128-000001.nc"
    old.write_bytes(b"preserve")
    assert pp.publish(work, scheduler_verified=True) == source
    assert old.read_bytes() == b"preserve"
    assert (source / "partition-manifest-000002.json").is_file()
    assert pp.publish(work, scheduler_verified=True) == source


def test_custom_destination_is_self_contained(tmp_path, monkeypatch):
    source, work, manifest = setup_case(tmp_path)
    monkeypatch.setattr(pp, "validate", lambda _: None)
    target = tmp_path / "custom"
    pp.publish(work, target, scheduler_verified=True)
    for src, dst in pp.publication_plan(work, manifest, target):
        assert dst.read_bytes() == src.read_bytes()
        assert not dst.is_symlink()


def test_conflict_aborts_before_copy(tmp_path, monkeypatch):
    source, work, manifest = setup_case(tmp_path)
    monkeypatch.setattr(pp, "validate", lambda _: None)
    conflict = source / "NICAS/mpas_nicas_local_000002-000002.nc"
    conflict.write_bytes(b"conflict")
    with pytest.raises(FileExistsError):
        pp.publish(work, scheduler_verified=True)
    assert conflict.read_bytes() == b"conflict"
    assert not (source / "VBAL/mpas_sampling_local_000002-000001.nc").exists()


def test_failed_job_cannot_publish(tmp_path, monkeypatch):
    source, work, manifest = setup_case(tmp_path)
    monkeypatch.setattr(pm, "job_details", lambda _: {"job_state": "F", "Exit_status": "255"})
    monkeypatch.setattr(pp, "validate", lambda _: pytest.fail("failed job must not validate"))
    with pytest.raises(RuntimeError, match="exit status 0"):
        pp.publish(work)


def test_dry_run_does_not_write(tmp_path):
    source, work, manifest = setup_case(tmp_path)
    target = tmp_path / "preview"
    pp.publish(work, target, dry_run=True)
    assert not target.exists()


def test_saved_destination(tmp_path, monkeypatch):
    source, work, manifest = setup_case(tmp_path)
    target = tmp_path / "saved"
    manifest["publish_dir"] = str(target)
    (work / "partition-manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(pp, "validate", lambda _: None)
    assert pp.publish(work, scheduler_verified=True) == target
