"""Prepare isolated global-to-local BUMP conversion using the covariance toolbox."""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import yaml

from .dirac_core.config_files import write_dirac_yaml
from .scheduler import bmatrix_job_spec, mpi_command, render_pbs
from .scientific_config import section
from .shell import qsub, require_file
from .vbal_core.model import toolbox_exe
from .vbal_core.static import link_static_files


def conversion_yaml(data: dict) -> dict:
    """Preserve the full B science contract and switch only BUMP I/O drivers."""
    data = deepcopy(data)
    for key in ("dirac", "output dirac", "diagnostic points", "covariance profile",
                "output perturbations", "output states", "output variance"):
        data.pop(key, None)
    covariance = data["background error"]
    covariance.pop("randomization size", None)
    nicas = covariance["saber central block"]["read"]["drivers"]
    nicas.update({"read local nicas": False, "read global nicas": True,
                  "write local nicas": True, "write global nicas": False,
                  "write nicas grids": True,
                  "compute nicas": False})
    blocks = [b for b in covariance["saber outer blocks"]
              if b["saber block name"] == "BUMP_VerticalBalance"]
    if len(blocks) != 1:
        raise ValueError("Expected exactly one BUMP_VerticalBalance block")
    blocks[0]["read"]["drivers"].update({
        "read local sampling": False, "read global sampling": True,
        "write local sampling": True, "write global sampling": False,
        "read vertical balance": True, "write vertical balance": True,
        "compute vertical balance": False, "compute vertical covariance": False,
    })
    return data


def prepare(config: dict, *, ranks: int, output: Path, vbal: Path, nicas: Path,
            stddev: Path, background: Path, template: Path, date: str,
            ranks_per_node: int | None = None) -> Path:
    """Use explicit global artifacts; never modify their original directories."""
    if ranks < 1:
        raise ValueError("MPI ranks must be positive")
    per_node = ranks_per_node if ranks_per_node is not None else ranks
    if per_node < 1 or ranks % per_node:
        raise ValueError("MPI ranks must be divisible by ranks per node")
    timestamp = datetime.strptime(date, "%Y-%m-%dT%H:%M:%SZ")
    config = deepcopy(config)
    config["mesh"]["nproc"] = ranks
    mesh = config["mesh"]
    partition = require_file(
        Path(mesh["partitions_dir"]) / f"{Path(mesh['graph']).name}.part.{ranks}",
        "target mesh partition",
    )
    vprefix = str(section(config, "vbal").get("files_prefix", "mpas"))
    nprefix = str(section(config, "nicas").get("files_prefix", "mpas"))
    sources = {
        "VBAL": [require_file(vbal / f"{vprefix}_{kind}.nc", kind)
                 for kind in ("sampling", "vbal")],
        "NICAS": [require_file(nicas / f"{nprefix}_nicas.nc", "global NICAS")],
    }
    stddev = require_file(stddev, "standard deviation").resolve()
    background = require_file(background, "JEDI background").resolve()
    template = require_file(template, "template fields").resolve()
    exe = toolbox_exe(config)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for name, files in sources.items():
        directory = output / name
        directory.mkdir()
        for source in files:
            (directory / source.name).symlink_to(source.resolve())
    link_static_files(config, output, background, template,
                      timestamp.strftime("%Y-%m-%d_%H:%M:%S"))
    path = output / "partition.yaml"
    write_dirac_yaml(config, path, date, output / "NICAS", stddev, output / "VBAL")
    data = conversion_yaml(yaml.safe_load(path.read_text()))
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    spec = bmatrix_job_spec(
        config, name="BPartition", run_dir=output,
        command=mpi_command(config, ranks, exe, "./partition.yaml", "./partition.runlog"),
    )
    script = render_pbs(spec)
    old = f"select=1:ncpus={ranks}:mpiprocs={ranks}:ompthreads=1"
    new = (f"select={ranks // per_node}:ncpus={per_node}:"
           f"mpiprocs={per_node}:ompthreads=1")
    if old not in script:
        raise RuntimeError("Unexpected PBS resource layout")
    (output / "qsub_partition.bash").write_text(script.replace(old, new, 1))
    manifest = {
        "ranks": ranks, "partition": str(partition.resolve()),
        "partition_sha256": hashlib.sha256(partition.read_bytes()).hexdigest(),
        "mesh": mesh["name"], "date": date, "vbal_prefix": vprefix,
        "nicas_prefix": nprefix, "stddev": str(stddev), "nicas_grids": True,
        "inputs": {k: [str(p.resolve()) for p in v] for k, v in sources.items()},
        "background": str(background), "template": str(template),
    }
    (output / "partition-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return output


def validate(output: Path) -> None:
    """Require successful toolbox termination and every expected local NetCDF."""
    import netCDF4

    manifest = json.loads((output / "partition-manifest.json").read_text())
    ranks = manifest["ranks"]
    log = (output / "partition.runlog").read_text(errors="replace")
    if "Finishing oops::ErrorCovarianceToolbox<MPAS> with status = 0" not in log:
        raise RuntimeError("Toolbox success marker missing")
    if any(s != "0" for s in re.findall(r"with status\s*=\s*(-?\d+)", log)):
        raise RuntimeError("Nonzero status in toolbox log")
    for directory, prefix, kinds in (
        ("VBAL", manifest["vbal_prefix"], ("sampling", "vbal")),
        ("NICAS", manifest["nicas_prefix"],
         ("nicas", "nicas_grids") if manifest.get("nicas_grids") else ("nicas",)),
    ):
        for kind in kinds:
            for rank in range(1, ranks + 1):
                path = output / directory / f"{prefix}_{kind}_local_{ranks:06d}-{rank:06d}.nc"
                require_file(path, "local covariance")
                if path.is_symlink() or not path.stat().st_size:
                    raise RuntimeError(f"Invalid local product: {path}")
                with netCDF4.Dataset(path):
                    pass
    partition = Path(manifest["partition"])
    if hashlib.sha256(partition.read_bytes()).hexdigest() != manifest["partition_sha256"]:
        raise RuntimeError("Target partition changed after preparation")


def submit(output: Path) -> str:
    job = qsub("qsub_partition.bash", output)
    (output / "job_id.txt").write_text(job + "\n")
    return job
