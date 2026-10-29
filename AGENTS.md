# SEAPATH Ansible — Agent Quick Reference

## Development Environment

- **Primary toolchain**: `cqfd` (Docker wrapper). All commands should be prefixed with `cqfd run` unless running natively.
- **Ansible version**: Exactly `2.16.x` is required. `prepare.sh` enforces this.
- **One-time setup**:
  ```bash
  cqfd init           # build the dev container
  cqfd -b prepare     # install galaxy deps, submodules, patches, plugins
  ```
- **Without cqfd**: install `ansible-core~=2.16.0`, `netaddr`, `six`, `jmespath`, `rsync`, then run `./prepare.sh`. `lxml` too for container workloads that declare `checks`.

## Lint / Format

- **Lint**: `cqfd -b lint`  (or `ansible-lint` natively)
- **Format**: `cqfd -b format`  (or `ansible-lint --fix=yaml` natively)
- **Pre-commit**: `pre-commit install` — runs `ansible-lint v26.1.1` on every commit.
- **Config**:
  - `.ansible-lint.yml` — skips `role-name`, warns on `no-handler` / `no-changed-when`
  - `.yamllint` — line-length max 1024 (allows ansible-lint --fix=yaml to work)

## Testing

- **Python unit tests**: `tox -e unit` runs the `tests/` suite with statement and
  branch coverage. Fails below the `COV_FAIL_UNDER` ratchet in `tox.ini` (99%);
  raise it when coverage improves, never lower it. Writes `coverage.xml` and
  `htmlcov/` at the repo root. Scope and exclusions live in `.coveragerc`.
- **Run all molecule tests**: `tox -m molecule`
- **Role tests only**: `tox -ie molecule-roles`  (runs `scripts/run-molecule-roles.sh`)
- **Playbook tests only**: `tox -e molecule-playbooks`  (runs from `playbooks/` dir)
- **Single role**: `cd roles/<role> && molecule test --all`
- **Backend**: Podman. Molecule tests require podman installed.
- **PR requirement**: Changes to Ansible roles or playbooks must include or update relevant Molecule tests. Docs-only/non-behavior changes are exempt; explain in the PR if a test cannot reasonably be added.

## CI Pipeline (PRs to `main`)

```
qa (ansible-lint) → unit (pytest + coverage) → molecule → debian / yocto / centos / oraclelinux integration
```

Integration tests run on self-hosted runners and use the external `seapath/ci` repo.

## Repo Structure & Entrypoints

- **Main setup playbook**: `playbooks/seapath_setup_main.yaml`
- **Debian hardening**: `playbooks/seapath_setup_hardening.yaml`
- **CI functional tests**: `playbooks/test_run_cukinia.yaml` runs Cukinia on
  hypervisors and VMs; `playbooks/ci_test.yaml` also deploys tests for Debian
  and OracleLinux.
- **CI latency tests**: `playbooks/test_run_cyclictest.yaml` runs separately on
  hypervisors and VMs. `.github/workflows/ci-yocto.yml` runs it on Welotec,
  its only Yocto board (the Aaeon board is disabled); SLES runs it for hypervisors and VMs. Debian and OracleLinux remain
  Cukinia-only.
  flags for skipping latency tests; workflow playbook selection controls reporting.
- **Example inventories**: `inventories/examples/` (cluster, standalone, vm-deployment, ovs)
- **Roles**: `roles/` — most have a `README`. Some include `molecule/` for unit tests.
- **Custom modules**: `library/`

## Important Ansible Config (`ansible.cfg`)

- `gathering = explicit` — facts are not gathered by default.
- `any_errors_fatal = True` — any host failure stops the playbook.
- `tags: skip = package-install` — package-install tag is skipped by default.
- `inventory = inventories/examples/seapath-cluster.yaml` — default inventory (mostly for CI).

## Submodules

```
roles/deploy_cukinia/files/cukinia   → https://github.com/savoirfairelinux/cukinia.git
roles/deploy_python3_setup_ovs/...   → https://github.com/seapath/python3-setup-ovs.git
roles/deploy_vm_manager/files/...    → https://github.com/seapath/vm_manager.git
```

Run `git submodule update --init --force` (done by `prepare.sh`) after clone or when submodules change.

## Gotchas

- **Always run `prepare.sh` after fresh clone or when `ansible-requirements.yaml` / submodules change.** It installs galaxy roles/collections, initializes submodules, and downloads Cockpit plugins.
- **Molecule playbooks** run from the `playbooks/` directory, not the repo root.
- **Molecule roles** are discovered dynamically — only roles with a `molecule/` directory are tested.
