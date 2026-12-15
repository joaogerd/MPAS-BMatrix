# MPAS-BMatrix


`MPAS-BMatrix` is the INPE/MONAN workflow for building, validating and
diagnosing static MPAS-JEDI/SABER/BUMP background-error covariance products.

The public command is:

```bash
mpas-bmatrix
```

## Choose a campaign explicitly

The program does **not** choose the old 240-km tutorial automatically:
every operational command needs `--config` with a selected case YAML.

The original fully composed B-matrix calibration lives under
[**testcase/tutorial-240km**](testcase/tutorial-240km/README.md), including
its eight scientific stage fragments and a manifest-driven runner. Copy
that directory to create an experiment at another resolution or period.
The matching MPAS forecasts are prepared with the corresponding
[MPASWF testcase](https://github.com/joaogerd/mpaswf/tree/main/testcase/tutorial-240km).

See the [second deep audit](docs/second-genericity-audit.md) for remaining scientific-output naming and sample-provenance constraints, along with verified geometry/rank/level fixes. The earlier [case-independence audit](docs/case-independence-audit.md) for residual
intentional NMC constraints, backward-compatibility allowances and CI scope.

## Scope

The repository starts at the **BFLOW** boundary. Forecast production is owned by
[`mpaswf`](https://github.com/joaogerd/mpaswf):

```text
mpaswf -> BFLOW -> VBAL -> HDIAG -> NICAS -> SO -> DIRAC -> PLOTS
```

`mpaswf` owns GFS/WPS, MPAS initialization/forecast integration and the
forecast-pair manifest. `MPAS-BMatrix` owns the covariance pipeline from BFLOW
onward.

The production workflow follows the current NCAR/MPAS-JEDI training pattern:
VBAL calibrates the vertical-balance coefficients, while HDIAG reads the
original NMC perturbation samples and applies the inverse VBAL transform in
memory through a `BUMP_VerticalBalance` outer block before the BUMP diagnostics.
The transformed ensemble is therefore not materialized as
`samplesUnbalanced/*.nc` in the normal workflow.

The historical `unbalance_core` implementation is retained temporarily as a
legacy diagnostic path for A/B validation against the previous materialized
workflow. It is not a production pipeline stage.

## Runtime software contract

MONAN-JEDI is the single producer of the MPAS/JEDI runtime used by both
`mpaswf` and `MPAS-BMatrix`.

For JACI, configure the two public ecosystem anchors:

```bash
export MONAN_JEDI_INSTALL_ROOT=/p/projetos/monan_das/$USER/build/monan-jedi
export STACK_ROOT=/path/to/validated/spack-stack
```

The first selects installed MONAN/MPAS/JEDI runtime products. The second selects
the external compiler/MPI/dependency environment reproduced by generated PBS
jobs. Neither variable denotes the MPAS-BMatrix repository or work directory.

The installed runtime is also the authority for stack identity. MPAS-BMatrix
reads:

```text
$MONAN_JEDI_INSTALL_ROOT/share/monan-jedi/install-manifest.json
```

and requires `ecosystem_contract_version: 2` for the maintained path.
`env_name`, `env_module`, `site_setup` and the stack module-tree layout are
therefore produced once by MONAN-JEDI instead of copied into this repository.
Only `STACK_ROOT` remains an operator choice.

MPAS-BMatrix derives runtime files from it, including:

```text
$MONAN_JEDI_INSTALL_ROOT/bin/mpasjedi_error_covariance_toolbox.x
$MONAN_JEDI_INSTALL_ROOT/bin/mpasjedi_variational.x
$MONAN_JEDI_INSTALL_ROOT/share/MPAS/core_atmosphere
$MONAN_JEDI_INSTALL_ROOT/share/monan-jedi/mpas-jedi/namelists/geovars.yaml
$MONAN_JEDI_INSTALL_ROOT/share/monan-jedi/mpas-jedi/namelists/keptvars.yaml
```

The normal production path does not require
`mpasjedi_unbalance_ensemble.x`, `MONAN_JEDI_SOURCE`, or a separately configured
`MONAN_JEDI_UNBALANCE_EXE`. The legacy unbalance implementation remains
available only for controlled comparison runs while this migration is being
validated.

For compatibility, the configuration loader still accepts the historical
`MONAN_JEDI_INSTALL` environment variable when `MONAN_JEDI_INSTALL_ROOT` is not
set, but emits a deprecation warning.

## Quick start

For a first complete run, start with the
[self-contained end-to-end tutorial](docs/end-to-end-tutorial.md). It includes
the minimum installation/environment commands, MPASWF forecast generation,
manifest hand-off, BFLOW creation, covariance stages and final validation in one
sequential page.

For deeper JACI installation details and environment troubleshooting, see
[Installation on JACI](docs/install-jaci.md).

The supported public commands are:

```bash
mpaswf --help
mpas-bmatrix --help
mpas-bmatrix check-config --config configs/jaci-x1.10242.yaml
```

`check-config` performs a side-effect-free filesystem/runtime preflight and
returns non-zero when mandatory install, stack, mesh or static resources are
missing.

Normal execution uses the installed `mpas-bmatrix` command and does not
require setting `PYTHONPATH` or invoking `python -m bmatrix`.

For the standard JACI configuration, the file containing the forecast pairs is
written by MPASWF at:

```text
/p/projetos/monan_das/<usuario>/work/mpaswf/products/mpas-forecast-manifest.tsv
```

Here, `<usuario>` means the JACI login name. In a shell command, `$USER`
fills that part automatically. The file must be generated by:

```bash
mpaswf run --phase manifest --config configs/jaci-x1.10242.yaml
```

## Documentation

- [End-to-end tutorial](docs/end-to-end-tutorial.md)
- [User guide](docs/user-guide.md)
- [Configuration](docs/configuration.md)
- [JACI quick start](docs/jaci-quickstart.md)
- [Stage products](docs/stage-products.md)
- [mpaswf forecast pairs](docs/mpaswf-pairs.md)
- [Operations](docs/operations.md)
- [B-matrix theory](docs/bmatrix-theory.md)
- [Scientific contract](docs/scientific-contract.md)
- [In-memory VBAL/HDIAG migration and A/B validation](docs/in-memory-vbal-hdiag.md)
- [Developer guide](docs/developer-guide.md)
- [Architecture](docs/architecture.md)
- [Testing](docs/testing.md)

## Development checks

```bash
cd "$BMATRIX_ROOT"
mkdir -p .pytest-tmp

TMPDIR="$BMATRIX_ROOT/.pytest-tmp" \
python -m pytest -p no:cacheprovider -q

python -m ruff check src/bmatrix tests
git diff --check
```


The `check-config` preflight mirrors the real runtime consumers: partition lookup
uses the configured graph basename, mandatory static/mesh resources cannot be
silently omitted, and `STACK_ROOT` may name either the checkout or its immediate
parent containing `spack-stack/`.

## Repartition existing global covariance products

See [global-to-local repartition](docs/partition.md) for the experimental `mpas-bmatrix partition` and `partition-validate` commands.
