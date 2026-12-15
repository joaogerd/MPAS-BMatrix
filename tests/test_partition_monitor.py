import json
from types import SimpleNamespace

import pytest

from bmatrix import partition_monitor as pm


def workspace(tmp_path):
    (tmp_path / "job_id.txt").write_text("123.pbs-ha\n")
    manifest = {"ranks": 2, "vbal_prefix": "mpas", "nicas_prefix": "mpas",
                "nicas_grids": True}
    (tmp_path / "partition-manifest.json").write_text(json.dumps(manifest))
    return manifest


def test_pbs_history(monkeypatch):
    def run(argv, **kwargs):
        assert argv == ["qstat", "-fx", "123.pbs-ha"]
        return SimpleNamespace(returncode=0, stderr="", stdout=
            "Job Id: 123.pbs-ha\n    job_state = F\n    Exit_status = 255\n"
            "    resources_used.mem = 1200kb\n")
    monkeypatch.setattr(pm.subprocess, "run", run)
    assert pm.job_details("123.pbs-ha")["Exit_status"] == "255"


def test_failed_job_not_validated(tmp_path, monkeypatch):
    workspace(tmp_path)
    monkeypatch.setattr(pm, "job_details", lambda _: {"job_state": "F", "Exit_status": "255"})
    monkeypatch.setattr(pm, "validate", lambda _: pytest.fail("must not validate failed job"))
    with pytest.raises(RuntimeError, match="255"):
        pm.monitor(tmp_path)


def test_finished_job_validated(tmp_path, monkeypatch, capsys):
    workspace(tmp_path)
    checked = []
    monkeypatch.setattr(pm, "job_details", lambda _: {"job_state": "F", "Exit_status": "0"})
    monkeypatch.setattr(pm, "validate", checked.append)
    pm.monitor(tmp_path)
    assert checked == [tmp_path]
    assert "validated" in capsys.readouterr().out


def test_product_count(tmp_path):
    manifest = workspace(tmp_path)
    (tmp_path / "VBAL").mkdir()
    (tmp_path / "VBAL/mpas_sampling_local_000002-000001.nc").write_bytes(b"x")
    (tmp_path / "VBAL/mpas_sampling_local_000002-000002.nc").touch()
    assert pm.product_count(tmp_path, manifest) == (1, 8)


def test_reconnect_ambiguous(tmp_path):
    for name in ("a", "b"):
        path = tmp_path / "work/bmatrix-partition" / name
        path.mkdir(parents=True)
        workspace(path)
    with pytest.raises(ValueError, match="specify its path"):
        pm.resolve_workspace(tmp_path)


def test_detach(tmp_path, monkeypatch, capsys):
    workspace(tmp_path)
    def interrupted(_):
        raise KeyboardInterrupt
    monkeypatch.setattr(pm, "job_details", interrupted)
    pm.monitor(tmp_path)
    assert "not cancelled" in capsys.readouterr().out
