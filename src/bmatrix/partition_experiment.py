"""Discover a prepared MONAN-JEDI cycle without a training configuration."""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from copy import deepcopy
from pathlib import Path

import yaml

from .partition import conversion_yaml


def one(paths, label):
    paths = sorted(paths)
    if len(paths) != 1:
        raise ValueError(f"{label}: expected one candidate, found {paths}")
    return paths[0]


def existing(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    return path


def discover(experiment, cycle=None, ranks=None):
    """Resolve the science configuration and exact target decomposition."""
    import netCDF4

    experiment = Path(experiment).resolve()
    if (experiment / "variational.yaml").is_file():
        root = experiment
        if cycle and root.name != cycle:
            raise ValueError("Cycle does not match the supplied directory")
    else:
        base = experiment / "work/jedi"
        candidates = [p for p in base.glob("*") if
                      re.fullmatch(r"\d{8}T\d{6}Z", p.name)
                      and (p / "variational.yaml").is_file()]
        if cycle:
            candidates = [p for p in candidates if p.name == cycle]
        root = one(candidates, "Prepared JEDI cycle (use --cycle if ambiguous)")
    science = yaml.safe_load(existing(root / "variational.yaml").read_text())
    cost = science["cost function"]
    iterations = science["variational"]["iterations"]
    geometry = deepcopy(iterations[0]["geometry"])
    if any(it.get("geometry") != geometry for it in iterations):
        raise ValueError("Multiple inner geometries are not supported")
    background = deepcopy(cost["background"])
    for key in ("nml_file", "streams_file"):
        existing(root / geometry[key])
    state = existing(root / background["filename"])
    invariant = one(root.glob("*.invariant.nc"), "Invariant")
    template = one(root.glob("templateFields.*.nc"), "Template")
    with netCDF4.Dataset(invariant) as ds:
        cells = len(ds.dimensions["nCells"])
        levels = len(ds.dimensions["nVertLevels"])
    for path in (state, template):
        with netCDF4.Dataset(path) as ds:
            if (len(ds.dimensions["nCells"]), len(ds.dimensions["nVertLevels"])) != (cells, levels):
                raise ValueError(f"Geometry mismatch: {path}")
    mesh = invariant.name.removesuffix(".invariant.nc")
    partitions = list(root.glob(f"{mesh}.graph.info.part.*"))
    if ranks is None:
        partition = one(partitions, "MPI partition")
        ranks = int(partition.name.rsplit(".", 1)[1])
    else:
        if ranks < 1:
            raise ValueError("MPI ranks must be positive")
        target = root / f"{mesh}.graph.info.part.{ranks}"
        if not target.is_file():
            old = one(partitions, "Existing MPI partition")
            target = old.resolve().parent / target.name
        partition = existing(target)
    values = [int(line) for line in partition.read_text().split()]
    if len(values) != cells or set(values) != set(range(ranks)):
        raise ValueError("Partition is inconsistent with the mesh or MPI ranks")
    covariance = deepcopy(cost["background error"])
    covariance.pop("no outer loop update", None)
    central = covariance["saber central block"]
    if central["saber block name"] != "BUMP_NICAS":
        raise ValueError("Expected BUMP_NICAS")
    vbal = one_block(covariance, "BUMP_VerticalBalance")
    stddev = one_block(covariance, "StdDev")["read"]["model file"]
    stddev_path = existing(root / stddev["filename"])
    with netCDF4.Dataset(stddev_path) as ds:
        for name, size in (("nCells", cells), ("nVertLevels", levels)):
            if name not in ds.dimensions or len(ds.dimensions[name]) != size:
                raise ValueError(f"StdDev geometry mismatch: {name}")
    sources = {}
    prefixes = {}
    for name, block, kinds in (("VBAL", vbal, ("sampling", "vbal")),
                               ("NICAS", central, ("nicas",))):
        io = block["read"]["io"]
        prefix = io["files prefix"]
        if Path(prefix).name != prefix or not prefix:
            raise ValueError("Invalid BUMP files prefix")
        prefixes[name] = prefix
        sources[name] = [existing(root / io["data directory"] / f"{prefix}_{k}.nc")
                         for k in kinds]
        io["data directory"] = name
    data = conversion_yaml({"geometry": geometry, "background": background,
                            "background error": covariance})
    # Use the exact inner geometry and background; no variational observations.
    data["background"]["transform model to analysis"] = False
    return dict(root=root, mesh=mesh, cells=cells, levels=levels, ranks=ranks,
                partition=partition, sources=sources, prefixes=prefixes,
                stddev=stddev_path, data=data, pbs=existing(root / "run_jedi.pbs"))


def one_block(covariance, name):
    return one([b for b in covariance["saber outer blocks"]
                if b["saber block name"] == name], name)


def pbs_script(source, root, output, ranks, ranks_per_node=None, *,
               queue=None, walltime=None, memory=None):
    """Reuse generated runtime setup, but replace the application and workdir."""
    lines = source.splitlines()
    launch = [i for i, line in enumerate(lines)
              if re.match(r"^\s*(?:\S*/)?mpi(?:exec|run)\s", line)
              and "mpasjedi_variational.x" in line]
    index = one(launch, "MPI application line")
    tokens = shlex.split(lines[index])
    exe_index = one([i for i, t in enumerate(tokens)
                     if Path(t).name == "mpasjedi_variational.x"], "JEDI executable")
    exe = Path(tokens[exe_index])
    if not exe.is_absolute():
        raise ValueError("Cannot resolve relative JEDI executable from PBS")
    toolbox = existing(exe.with_name("mpasjedi_error_covariance_toolbox.x"))
    if not toolbox.stat().st_mode & 0o111:
        raise ValueError(f"Toolbox is not executable: {toolbox}")
    launcher = tokens[:exe_index]
    rank_flag = one([i for i, t in enumerate(launcher) if t in ("-n", "-np")],
                    "MPI rank flag")
    launcher[rank_flag + 1] = str(ranks)
    select_pattern = re.compile(r"^(#PBS\s+-l\s+select=)(\d+)(:.*)$")
    select_index = one([i for i, line in enumerate(lines[:index])
                        if select_pattern.match(line)], "PBS select")
    match = select_pattern.match(lines[select_index])
    suffix = match.group(3)
    fields = dict(part.split("=", 1) for part in suffix.split(":") if "=" in part)
    old_per_node = int(fields["mpiprocs"])
    old_ncpus = int(fields["ncpus"])
    per_node = old_per_node if ranks_per_node is None else ranks_per_node
    if per_node < 1 or ranks % per_node or old_ncpus % old_per_node:
        raise ValueError("Specify a compatible --ranks-per-node")
    cpus = per_node * (old_ncpus // old_per_node)
    suffix = re.sub(r":mpiprocs=\d+", f":mpiprocs={per_node}", suffix)
    suffix = re.sub(r":ncpus=\d+", f":ncpus={cpus}", suffix)
    if queue is not None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", queue):
            raise ValueError("Invalid PBS queue")
        qi = one([i for i, line in enumerate(lines[:index])
                  if re.match(r"^#PBS\s+-q\s+", line)], "PBS queue")
        lines[qi] = "#PBS -q " + queue
        # Let PBS choose the worktype default for the new queue.
        suffix = re.sub(r":worktype=[^:]+", "", suffix)
    if walltime is not None:
        if not re.fullmatch(r"\d+:[0-5]\d:[0-5]\d", walltime) or walltime == "00:00:00":
            raise ValueError("Walltime must be positive HH:MM:SS")
        wi = one([i for i, line in enumerate(lines[:index])
                  if re.match(r"^#PBS\s+-l\s+walltime=", line)], "PBS walltime")
        lines[wi] = "#PBS -l walltime=" + walltime
    if memory is not None:
        if not re.fullmatch(r"[1-9]\d*(?:kb|mb|gb|tb)", memory.lower()):
            raise ValueError("Memory per node must be a PBS size, e.g. 1200gb")
        suffix = re.sub(r":mem=[^:]+", "", suffix) + ":mem=" + memory.lower()
    lines[select_index] = match.group(1) + str(ranks // per_node) + suffix
    # Site bootstrap may cd into the stack and back several times.
    # Redirect only literal changes to the source cycle; retain stack setup.
    root = Path(root).resolve()
    cycle_changes = []
    for i, line in enumerate(lines[:index]):
        if not re.match(r"^\s*cd\s+", line):
            continue
        try:
            args = shlex.split(line, comments=True)
        except ValueError:
            continue
        if len(args) == 2 and Path(args[1]).is_absolute():
            if Path(args[1]).resolve() == root:
                cycle_changes.append(i)
    if not cycle_changes:
        raise ValueError("No literal PBS cd to the selected JEDI cycle")
    for i in cycle_changes:
        lines[i] = "cd " + shlex.quote(str(output))
    for i in range(index):
        if lines[i].startswith("#PBS -N "):
            lines[i] = "#PBS -N BPartition"
        elif re.match(r"^#PBS\s+-[oe]\s", lines[i]):
            raise ValueError("Explicit PBS output paths require manual review")
        else:
            lines[i] = lines[i].replace(str(exe), str(toolbox))
    command = shlex.join([*launcher, str(toolbox), "partition.yaml"])
    # Ensure relative application paths resolve in the isolated workspace,
    # regardless of the final directory selected by the site bootstrap.
    return "\n".join(lines[:index] + [
        "cd " + shlex.quote(str(output)),
        command + " > partition.runlog 2> stderr.log", "",
    ])


def prepare_experiment(experiment, *, cycle=None, ranks=None, output=None,
                       ranks_per_node=None, dry_run=False,
                       queue=None, walltime=None, memory=None,
                       publish=False, publish_dir=None):
    plan = discover(experiment, cycle, ranks)
    root = plan["root"]
    ranks = plan["ranks"]
    output = Path(output or root.parent.parent / "bmatrix-partition" /
                  f"{root.name}-np{ranks}").resolve()
    if output.exists():
        raise FileExistsError(output)
    script = pbs_script(plan["pbs"].read_text(), root, output, ranks, ranks_per_node,
                        queue=queue, walltime=walltime, memory=memory)
    data = plan["data"]
    # The SABER toolbox constructs the covariance when dirac is absent.
    # Use analysis-space increments, not the full forecast-state variable list.
    data["increment variables"] = list(data["background error"]["linear variable change"]["output variables"])
    std = one_block(data["background error"], "StdDev")["read"]["model file"]
    std["date"] = data["background"]["date"]
    manifest = {"mode": "covariance-construction", "ranks": ranks, "mesh": plan["mesh"], "cells": plan["cells"],
                "levels": plan["levels"], "cycle": str(root),
                "partition": str(plan["partition"].resolve()),
                "partition_sha256": hashlib.sha256(plan["partition"].read_bytes()).hexdigest(),
                "vbal_prefix": plan["prefixes"]["VBAL"],
                "nicas_prefix": plan["prefixes"]["NICAS"],
                "stddev": str(plan["stddev"].resolve()),
                "nicas_grids": True,
                "inputs": {k: [str(p.resolve()) for p in v]
                           for k, v in plan["sources"].items()}}
    if publish:
        from .partition_publish import destination, publication_plan
        target = destination(manifest, publish_dir)
        if target == output or output in target.parents:
            raise ValueError("Publication destination must be outside the workspace")
        manifest["publish_dir"] = str(target)
        print(f"Publish destination: {target}")
        print(f"Planned files: {len(publication_plan(output, manifest, target))}")
    if dry_run:
        print(yaml.safe_dump(data, sort_keys=False))
        print(json.dumps({**manifest, "output": str(output)}, indent=2))
        print(script)
        return output
    output.mkdir(parents=True, exist_ok=False)
    # Stage only runtime input files, never link a writable directory from the DA run.
    for path in root.iterdir():
        if path.is_symlink() and not path.exists():
            raise FileNotFoundError(f"Broken runtime link: {path}")
        if path.is_file() and (path.name.startswith(("stream_list.", "templateFields."))
                               or path.name.endswith((".nc", ".TBL", ".DBL"))
                               or path.name in ("geovars.yaml", "keptvars.yaml")
                               or path.name.startswith(("RRTMG_", "OZONE_"))):
            (output / path.name).symlink_to(path.resolve())
    (output / plan["partition"].name).symlink_to(plan["partition"].resolve())
    for key in ("nml_file", "streams_file"):
        source = root / data["geometry"][key]
        destination = output / source.name
        text = source.read_text()
        if key == "nml_file":
            text, count = re.subn(
                r"(?m)^(\s*config_block_decomp_file_prefix\s*=\s*)['\"][^'\"]+['\"]",
                lambda m: m.group(1) + "'" + plan["partition"].name.rsplit(".", 1)[0] + ".'",
                text,
            )
            if count != 1:
                raise ValueError("Cannot identify MPAS partition prefix")
        destination.write_text(text)
        data["geometry"][key] = destination.name
    # Existing background and standard deviation are input-only absolute paths.
    data["background"]["filename"] = str((root / data["background"]["filename"]).resolve())
    std = one_block(data["background error"], "StdDev")["read"]["model file"]
    std["filename"] = str(plan["stddev"].resolve())
    for directory, files in plan["sources"].items():
        target = output / directory
        target.mkdir()
        for file in files:
            (target / file.name).symlink_to(file.resolve())
    (output / "partition.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    (output / "qsub_partition.bash").write_text(script)
    (output / "partition-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return output
