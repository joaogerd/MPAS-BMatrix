# Global-to-local covariance repartition (experimental)

Use existing global VBAL sampling, VBAL and merged NICAS products rather than
retraining. The command prepares a new isolated workspace and uses the existing
covariance toolbox and PBS environment. The configuration omits Dirac and
randomization; SABER constructs the covariance without applying it to an increment.

```bash
mpas-bmatrix partition --config "$CONFIG" --mpi-ranks 256 \
  --ranks-per-node "$RANKS_PER_NODE" --output "$OUTPUT" \
  --vbal "$GLOBAL_VBAL_DIR" --nicas "$GLOBAL_NICAS_DIR" \
  --stddev "$STDDEV" --background "$JEDI_BACKGROUND" \
  --template "$TEMPLATE_FIELDS" --date "$BACKGROUND_DATE"
cd "$OUTPUT"
qsub qsub_partition.bash
mpas-bmatrix partition-validate "$OUTPUT"
```

Alternatively append --submit to the preparation command. Validate only after
the job has finished. The output directory must not exist. The date must be UTC
ISO format, e.g. 2026-01-30T00:00:00Z, matching the input state. Background must
already be suitable for the full-B toolbox; template is the matching MPAS
templateFields source. Use the same scientific case configuration, mesh,
vertical grid, aliases, BUMP version and partition file as the target DA run.
The selected ranks override mesh.nproc only for this run. Set ranks per node
according to the site allocation; omitted means one node.

Global files are symlinked into new VBAL and NICAS subdirectories; the original
products are not overwritten. STDDEV remains unchanged. The manifest records
the target graph partition checksum and source paths. Validation requires a
successful toolbox log, readable NetCDF files for every expected rank and
unchanged partition checksum. It does not certify scientific equivalence.
Compare a local-read DIRAC run against a global-read reference before deploying.
Do not copy products to a shared operational directory before validation.
The compiled SABER version and actual 30-km memory/I/O behavior must be tested
on JACI. Additional NICAS grid products may be required by particular versions.

Upstream implementation reference:
https://github.com/JCSDA/saber/blob/d7fd6660e47aaf0496701e53a09a68fdec10f25e/src/saber/bump/type_vbal.fypp#L1406-L1407


## Automatic discovery from a prepared MONAN-JEDI experiment

```bash
mpas-bmatrix partition . --dry-run
mpas-bmatrix partition . --submit
mpas-bmatrix partition-validate work/bmatrix-partition/20260130T000000Z-np256
```

The experiment mode reads variational.yaml and run_jedi.pbs from the prepared
cycle. If multiple cycles exist, select one with --cycle YYYYMMDDTHHMMSSZ.
A prepared cycle directory can also be supplied directly. The target rank count
defaults to the staged graph partition; --mpi-ranks selects a different
available partition. The PBS layout is inherited, optionally overridden by
--ranks-per-node. No training YAML is needed. Dry run prints the resolved
configuration and PBS plan without writing files. Review the inherited bootstrap
before submitting. The default output is a new directory under
work/bmatrix-partition; the existing experiment and covariance data are not
intentionally modified. This mode supports the prepared static SABER
BUMP_NICAS/VerticalBalance recipe, not arbitrary hybrid or multiresolution
configurations. No DIRAC diagnostic is performed. Validation includes
NICAS grids as well as the three primary local product sets. Runtime verification
on JACI remains mandatory.

For JACI auxiliary nodes, use a fresh output directory to preserve failed attempts:

```bash
mpas-bmatrix partition . --queue aux --mpi-ranks 256 --ranks-per-node 256 \\
  --walltime 04:00:00 --memory 1200gb \\
  --output work/bmatrix-partition/20260130T000000Z-np256-aux --dry-run
```

Replace --dry-run with --submit after reviewing the rendered configuration.
Memory is requested per node, not per rank. The queue's default worktype applies.
The options queue, walltime and memory are supported in experiment discovery mode.
The no-Dirac path is documented by SABER ErrorCovarianceToolbox.h at commit
d7fd6660e47aaf0496701e53a09a68fdec10f25e. Confirm the installed binary supports
this path. Construction itself may still require substantial memory.


## Monitor a submitted job

Append --wait --poll-seconds 30 to --submit for the interactive Braille
spinner. Without --wait submission remains nonblocking. Reattach to an existing
job without resubmitting:

```bash
mpas-bmatrix partition-monitor work/bmatrix-partition/20260130T000000Z-np256-aux
```

The monitor queries qstat -fx once per interval, shows scheduler walltime and
reported memory, the last recognized scientific log marker, and the number of
nonempty local products. File count is not proof of scientific progress or
validity. A successful scheduler exit is followed by output validation; failed
or unavailable scheduler status is not treated as success. Ctrl+C detaches
without cancelling the PBS job. If several submitted workspaces exist, provide
the exact workspace path. Redirected output uses persistent status lines.


## Publish validated covariance products

In experiment discovery mode, append --publish to --submit --wait to publish
after successful PBS completion and structural validation. The default target
is inferred from the common root of VBAL, NICAS and HDIAG inputs. Set
--publish-dir to a different covariance root if desired.

```bash
mpas-bmatrix partition . --queue aux --mpi-ranks 256 --walltime 04:00:00 \
  --memory 1200gb --submit --wait --publish \
  --publish-dir /path/to/covariance/x1.655362_30km/55levels
mpas-bmatrix partition-publish work/bmatrix-partition/20260130T000000Z-np256-aux \
  --publish-dir /path/to/covariance/x1.655362_30km/55levels
```

The standalone command also accepts --dry-run and uses a previously recorded
destination if present; otherwise it infers the original root. A custom root
receives the required global VBAL/NICAS and StdDev inputs as physical copies
plus the validated local products. Additional training diagnostics and other
rank counts are not copied. Identical files are preserved; differing existing
files abort publication. A per-root lock serializes cooperating publishers;
files are staged and installed without replacement. The receipt
partition-manifest-NNNNNN.json records partition SHA-256 and input paths.
Publication is per-file atomic, not an atomic switch of the entire dataset.
Do not start assimilation against the new rank count until publication finishes.
If the monitor is detached, reconnect to complete automatic publication or run
partition-publish explicitly. Historical PBS status must remain available.
Structural validation does not establish scientific equivalence.
