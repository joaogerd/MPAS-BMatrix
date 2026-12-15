from bmatrix.partition import conversion_yaml


def test_conversion_preserves_science_and_original():
    original = {"background error": {
        "saber central block": {"read": {
            "drivers": {"read local nicas": True, "multivariate strategy": "univariate"},
            "grids": [{"variables": ["t"]}, {"variables": ["ps"]}],
        }},
        "saber outer blocks": [
            {"saber block name": "StdDev", "read": {"model file": "stddev.nc"}},
            {"saber block name": "BUMP_VerticalBalance", "read": {
                "drivers": {"read local sampling": True, "read vertical balance": True},
                "vertical balance": {"vbal": ["unchanged"]},
            }},
        ],
    }}
    original["dirac"] = {"ndir": 1}
    original["output dirac"] = {"filename": "unused.nc"}
    original["background error"]["randomization size"] = 10
    converted = conversion_yaml(original)
    assert "dirac" not in converted
    assert "output dirac" not in converted
    assert "randomization size" not in converted["background error"]
    assert "dirac" in original
    result = converted["background error"]
    nicas = result["saber central block"]["read"]
    assert nicas["drivers"]["read global nicas"]
    assert nicas["drivers"]["write local nicas"]
    assert not nicas["drivers"]["read local nicas"]
    assert nicas["grids"] == [{"variables": ["t"]}, {"variables": ["ps"]}]
    vbal = result["saber outer blocks"][1]["read"]
    assert vbal["drivers"]["read global sampling"]
    assert vbal["drivers"]["write local sampling"]
    assert vbal["drivers"]["write vertical balance"]
    assert not vbal["drivers"]["compute vertical balance"]
    assert vbal["vertical balance"] == {"vbal": ["unchanged"]}
    assert original["background error"]["saber central block"]["read"]["drivers"]["read local nicas"]


def test_pbs_reuses_resources(tmp_path):
    from bmatrix.partition_experiment import pbs_script

    root = tmp_path / "cycle"
    root.mkdir()
    output = tmp_path / "output"
    exe = tmp_path / "mpasjedi_variational.x"
    toolbox = tmp_path / "mpasjedi_error_covariance_toolbox.x"
    toolbox.touch()
    toolbox.chmod(0o755)
    source = f"""#!/bin/bash
#PBS -N jedi
#PBS -l select=2:ncpus=128:mpiprocs=128
#PBS -q pesqmini
#PBS -l walltime=00:30:00
set -euo pipefail
cd {root}
cd /opt/spack-stack
export OMP_NUM_THREADS=1
cd {root}
mpiexec -n 256 {exe} variational.yaml > jedi.stdout.log 2> jedi.stderr.log
"""
    result = pbs_script(source, root, output, 256)
    assert "select=2:ncpus=128:mpiprocs=128" in result
    assert f"cd {output}" in result
    assert f"mpiexec -n 256 {toolbox} partition.yaml" in result
    assert "variational.yaml" not in result
    assert "pesqmini" in result
    assert "cd /opt/spack-stack" in result
    assert f"cd {root}\n" not in result
    assert result.splitlines()[-2] == f"cd {output}"
    aux = pbs_script(source, root, output, 256, 256, queue="aux",
                     walltime="04:00:00", memory="1200gb")
    assert "#PBS -q aux" in aux
    assert "select=1:ncpus=256:mpiprocs=256:mem=1200gb" in aux
    assert "#PBS -l walltime=04:00:00" in aux
