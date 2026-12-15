"""Publish validated local covariance products without overwriting shared data."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from .partition import validate


def destination(manifest, override=None):
    if override is not None:
        return Path(override).resolve()
    roots = set()
    for group in ("VBAL", "NICAS"):
        for name in manifest["inputs"][group]:
            p = Path(name)
            if p.parent.name != group:
                raise ValueError("Cannot infer covariance root; use --publish-dir")
            roots.add(p.parent.parent.resolve())
    std = Path(manifest["stddev"])
    if std.parent.name != "HDIAG":
        raise ValueError("Cannot infer covariance root; use --publish-dir")
    roots.add(std.parent.parent.resolve())
    if len(roots) != 1:
        raise ValueError("Covariance inputs have different roots; use --publish-dir")
    return roots.pop()


def publication_plan(workspace, manifest, target):
    """Enumerate exact products and required global inputs, not broad globs."""
    ranks = manifest["ranks"]
    if not isinstance(ranks, int) or ranks < 1:
        raise ValueError("Invalid rank count in manifest")
    groups = [("VBAL", manifest["vbal_prefix"], "sampling"),
              ("VBAL", manifest["vbal_prefix"], "vbal"),
              ("NICAS", manifest["nicas_prefix"], "nicas")]
    if manifest.get("nicas_grids"):
        groups.append(("NICAS", manifest["nicas_prefix"], "nicas_grids"))
    files = []
    for group, prefix, kind in groups:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", prefix):
            raise ValueError("Invalid covariance prefix")
        for rank in range(1, ranks + 1):
            name = f"{prefix}_{kind}_local_{ranks:06d}-{rank:06d}.nc"
            files.append((workspace / group / name, target / group / name))
    for group in ("VBAL", "NICAS"):
        for name in manifest["inputs"][group]:
            source = Path(name).resolve()
            files.append((source, target / group / source.name))
    std = Path(manifest["stddev"]).resolve()
    files.append((std, target / "HDIAG" / std.name))
    return files


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same(source, target):
    if target.is_symlink() or not target.is_file():
        return False
    return (source.samefile(target) or
            (source.stat().st_size == target.stat().st_size and
             checksum(source) == checksum(target)))


def _exists(path):
    return path.exists() or path.is_symlink()


def publish(workspace, override=None, *, dry_run=False, scheduler_verified=False):
    """Require successful PBS exit and structural validation before publication.

    Each new file is staged on the target filesystem and linked into its final
    name without replacement. The completion receipt is written last.
    """
    workspace = Path(workspace).resolve()
    manifest = json.loads((workspace / "partition-manifest.json").read_text())
    target = destination(manifest, override if override is not None else manifest.get("publish_dir"))
    if target == workspace or workspace in target.parents:
        raise ValueError("Publication destination must be outside the workspace")
    plan = publication_plan(workspace, manifest, target)
    if dry_run:
        print(f"Publish destination: {target}")
        print(f"Planned files: {len(plan)} (including global inputs)")
        return target
    if not scheduler_verified:
        from .partition_monitor import job_details
        jobid = (workspace / "job_id.txt").read_text().strip()
        if not re.fullmatch(r"\d+(?:\.[A-Za-z0-9_.-]+)?", jobid):
            raise ValueError("Invalid PBS job ID")
        fields = job_details(jobid)
        if fields["job_state"].strip() not in ("F", "X", "C") or fields.get("Exit_status", "").strip() != "0":
            raise RuntimeError("Publication requires a finished PBS job with exit status 0")
    validate(workspace)
    # Preflight every conflict before creating or modifying any destination file.
    pending = []
    for source, dest in plan:
        if not source.is_file():
            raise FileNotFoundError(source)
        if dest.parent.is_symlink():
            raise ValueError(f"Refusing symlink destination directory: {dest.parent}")
        if _exists(dest):
            if not _same(source, dest):
                raise FileExistsError(f"Conflicting existing covariance product: {dest}")
        else:
            pending.append((source, dest))
    ranks = manifest["ranks"]
    receipt = target / f"partition-manifest-{ranks:06d}.json"
    provenance = {"mesh": manifest["mesh"], "ranks": ranks,
                  "partition_sha256": manifest["partition_sha256"],
                  "inputs": manifest["inputs"], "stddev": manifest["stddev"],
                  "workspace": str(workspace), "files": [str(d.relative_to(target)) for _, d in plan]}
    if _exists(receipt):
        if receipt.is_symlink() or not receipt.is_file():
            raise FileExistsError(receipt)
        previous = json.loads(receipt.read_text())
        for key in ("mesh", "ranks", "partition_sha256"):
            if previous.get(key) != provenance[key]:
                raise FileExistsError(f"Conflicting partition provenance: {receipt}")
    target.mkdir(parents=True, exist_ok=True)
    # Serialize cooperating publishers of the same rank count.
    lock = target / ".partition-publish.lock"
    lock.mkdir()
    created = []
    try:
        # Repeat conflict checks under the lock, including the receipt.
        for source, dest in plan:
            if _exists(dest) and not _same(source, dest):
                raise FileExistsError(f"Conflicting existing covariance product: {dest}")
        if _exists(receipt):
            if receipt.is_symlink() or not receipt.is_file():
                raise FileExistsError(receipt)
            previous = json.loads(receipt.read_text())
            if any(previous.get(key) != provenance[key] for key in ("mesh", "ranks", "partition_sha256")):
                raise FileExistsError(f"Conflicting partition provenance: {receipt}")
        pending = [(source, dest) for source, dest in plan if not _exists(dest)]
        for source, dest in pending:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.parent.is_symlink():
                raise ValueError(f"Refusing symlink destination directory: {dest.parent}")
            fd, tmp = tempfile.mkstemp(prefix=".partition-", dir=dest.parent)
            os.close(fd)
            try:
                shutil.copy2(source, tmp)
                os.link(tmp, dest)  # atomic per file, fails if name already exists
                created.append(dest)
            finally:
                Path(tmp).unlink(missing_ok=True)
        if not _exists(receipt):
            fd, tmp = tempfile.mkstemp(prefix=".partition-receipt-", dir=target)
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump(provenance, stream, indent=2)
                    stream.write("\n")
                os.chmod(tmp, 0o644)
                os.link(tmp, receipt)
                created.append(receipt)
            finally:
                Path(tmp).unlink(missing_ok=True)
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    finally:
        lock.rmdir()
    print(f"Published {len(pending)} new files; preserved {len(plan)-len(pending)} existing files: {target}")
    return target
