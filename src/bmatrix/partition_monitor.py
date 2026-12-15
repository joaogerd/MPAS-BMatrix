"""Reconnectable PBS monitor for covariance repartition jobs."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import time

from .shell import _SPINNER_FRAMES, _paint, _format_elapsed, _erase_spinner_line
from .partition import validate


def job_details(jobid):
    """Query active jobs and historical records in a single scheduler call."""
    proc = subprocess.run(["qstat", "-fx", jobid], capture_output=True,
                          text=True, check=False, timeout=30)
    if proc.returncode:
        raise RuntimeError(f"Cannot query PBS job {jobid}: {proc.stderr.strip()}")
    fields = dict(re.findall(r"(?m)^\s*([\w.]+)\s*=\s*([^\r\n]+)", proc.stdout))
    if not fields.get("job_state"):
        raise RuntimeError(f"PBS did not return a state for {jobid}")
    return fields


def resolve_workspace(path):
    path = Path(path).resolve()
    if (path / "job_id.txt").is_file() and (path / "partition-manifest.json").is_file():
        return path
    candidates = sorted(p.parent for p in
                        (path / "work/bmatrix-partition").glob("*/job_id.txt")
                        if (p.parent / "partition-manifest.json").is_file())
    if len(candidates) != 1:
        raise ValueError(f"Expected one submitted workspace; specify its path: {candidates}")
    return candidates[0]


def product_count(output, manifest):
    ranks = manifest["ranks"]
    groups = [("VBAL", manifest["vbal_prefix"], "sampling"),
              ("VBAL", manifest["vbal_prefix"], "vbal"),
              ("NICAS", manifest["nicas_prefix"], "nicas")]
    if manifest.get("nicas_grids"):
        groups.append(("NICAS", manifest["nicas_prefix"], "nicas_grids"))
    count = 0
    for directory, prefix, kind in groups:
        pattern = f"{prefix}_{kind}_local_{ranks:06d}-*.nc"
        for p in (output / directory).glob(pattern):
            match = re.fullmatch(r".*-(\d{6})\.nc", p.name)
            if match and 1 <= int(match[1]) <= ranks and not p.is_symlink():
                try:
                    count += int(p.stat().st_size > 0)
                except FileNotFoundError:
                    pass
    return count, len(groups) * ranks


def scientific_stage(output):
    """Report the last recognizable log marker, not an inferred percentage."""
    path = output / "partition.runlog"
    if not path.is_file():
        return "waiting for log"
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 131072))
        lines = stream.read().decode(errors="replace").splitlines()
    for line in reversed(lines):
        if line.startswith("Full configuration"):
            continue
        if re.search(r"read global|write local|write .*grids|vertical balance|NICAS parameters|sampling|create geom|Finishing oops", line, re.I):
            return line.strip()[:100]
    return "initializing"


def monitor(path, poll_seconds=30):
    if poll_seconds < 1:
        raise ValueError("Poll interval must be positive")
    output = resolve_workspace(path)
    jobid = (output / "job_id.txt").read_text().strip()
    if not re.fullmatch(r"\d+(?:\.[A-Za-z0-9_.-]+)?", jobid):
        raise ValueError("Invalid PBS job ID")
    manifest = json.loads((output / "partition-manifest.json").read_text())
    interactive = sys.stdout.isatty()
    start = time.monotonic()
    next_poll = start
    frame = 0
    summary = ""
    stage = ""
    failures = 0
    try:
        while True:
            now = time.monotonic()
            if now >= next_poll:
                try:
                    fields = job_details(jobid)
                    failures = 0
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    failures += 1
                    if failures >= 3:
                        raise RuntimeError(f"PBS status unavailable; reconnect later: {exc}") from exc
                    summary = f"PBS unavailable ({failures}/3)"
                    stage = str(exc)[:100]
                else:
                    state = fields["job_state"].strip()
                    count, expected = product_count(output, manifest)
                    stage = scientific_stage(output)
                    summary = (f"{state} | wall {fields.get('resources_used.walltime', '--')} | "
                               f"RAM {fields.get('resources_used.mem', '--')} | "
                               f"files {count}/{expected}")
                    if state in ("F", "X", "C"):
                        if interactive:
                            _erase_spinner_line()
                        exit_status = fields.get("Exit_status", "").strip()
                        if exit_status != "0":
                            raise RuntimeError(f"PBS {jobid}: state {state}, exit {exit_status or 'unknown'}; inspect {output}")
                        print(f"PBS {jobid}: exit 0; validating {count}/{expected} files", flush=True)
                        validate(output)
                        print(_paint("✓", "green"), "Local covariance products validated.", flush=True)
                        if manifest.get("publish_dir"):
                            from .partition_publish import publish
                            publish(output, manifest["publish_dir"], scheduler_verified=True)
                        return
                next_poll = time.monotonic() + poll_seconds
                if not interactive:
                    print(f"[RUN] {jobid} | {summary} | {stage}", flush=True)
            if interactive:
                elapsed = _format_elapsed(time.monotonic() - start)
                remaining = max(0, int(next_poll - time.monotonic()))
                line = f"{_SPINNER_FRAMES[frame]} {jobid} | {summary} | {elapsed} | next {remaining}s | {stage}"
                sys.stdout.write("\r\033[2K" + _paint(line, "cyan"))
                sys.stdout.flush()
                frame = (frame + 1) % len(_SPINNER_FRAMES)
            time.sleep(min(0.1 if interactive else poll_seconds,
                           max(0.01, next_poll - time.monotonic())))
    except KeyboardInterrupt:
        if interactive:
            _erase_spinner_line()
        print(f"Monitor detached; PBS job {jobid} not cancelled.", flush=True)
        print(f"Reconnect: mpas-bmatrix partition-monitor {output}", flush=True)
    finally:
        if interactive:
            _erase_spinner_line()
