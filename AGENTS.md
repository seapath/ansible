# SEAPATH Ansible — Agent Quick Reference

## What is SEAPATH

SEAPATH (LF Energy) is a real-time virtualization platform for **electrical
substation automation**: it runs protection/automation functions (IEC 61850:
Sampled Values, GOOSE) as VMs and containers on standard servers, with hard
latency guarantees. This repo is the **configuration layer**: Ansible playbooks
that turn freshly imaged machines (Debian ISO or Yocto image, built in sibling
repos) into standalone hypervisors or a highly-available cluster.

## System architecture (mental model)

A SEAPATH machine is a Linux KVM hypervisor with:

- **libvirt/QEMU** guests, disks on **Ceph RBD** in cluster mode (deployed via
  `cephadm`), local disks in standalone mode.
- **Open vSwitch** networking (+ optional SR-IOV) for guest traffic; a separate
  administration network.
- **Real-time tuning**: isolated CPUs (`isolcpus`), tuned profiles, NIC IRQ
  affinity pinning, dynamic per-VM CPU pinning (`seapath_alloc`).
  Latency is validated with cyclictest/cukinia in CI.
- **PTP time sync** (timemaster/linuxptp), propagated to guests.
- Cluster mode: **3+ nodes** with **Corosync/Pacemaker** HA; VMs are cluster
  resources managed through **vm_manager** (submodule, Python CLI).
- Observability/admin: Cockpit, SNMP, syslog-ng, Prometheus node_exporter
  textfile collectors.

Inventory groups you will meet everywhere: `hypervisors`, `cluster_machines`,
`standalone_machine`, `observers`, `mons`/`osds`/`clients` (Ceph), `VMs`.

## Role map (roles/, about 60 roles, grouped by prefix)

| Prefix / role | Purpose |
|---|---|
| `network_*` | OVS bridges, systemd-networkd/netplan, cluster network, SR-IOV |
| `cephadm*`, `ceph_*` | Ceph deployment and expansion |
| `configure_*` | Host config: hypervisor RT tuning, libvirt, HA, hardening, NIC IRQ affinity |
| `deploy_*` | Payloads: VMs, vm_manager, seapath_alloc (CPU pinning), cukinia tests, Cockpit |
| `ci_*` | CI-only helpers (snapshots, test images) |
| `timemaster`, `snmp`, `syslog_ng_client`, `iptables` | Time sync, monitoring, logging, firewall |
| `update`, `backup_restore`, `vmmgrapi` | Lifecycle: updates, backup, VM manager REST API |

Key playbooks: `seapath_setup_main.yaml` (full setup),
`cluster_setup_{cephadm,ha,libvirt}.yaml`, `deploy_vms_{cluster,standalone}.yaml`,
`replace_machine_*.yaml` (node replacement), `seapath_update_*.yaml`.

## Domain invariants (read before hunting bugs)

- **Real time is the product.** Anything touching isolated CPUs, tuned, IRQ
  affinity, CPU pinning or PTP can silently break latency guarantees. The RT
  invariants of dynamic pinning are documented in
  `roles/seapath_alloc/ARCHITECTURE.md`: read it before touching that
  role; it also has a pytest suite (see its README).
- **Playbooks re-run on live substations.** Idempotence matters: unnecessary
  `changed` states can trigger handlers that restart services under live VMs.
- **A failing host aborts everything** (`any_errors_fatal = True`) and facts
  are **not** gathered unless a play asks (`gathering = explicit`).
- Licensing: SPDX headers, Apache-2.0 for code, CC-BY-4.0 for docs.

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
qa (ansible-lint) → unit (pytest + coverage) → molecule → debian / yocto / sles / oraclelinux / virtual-cluster integration
```

Integration tests run on self-hosted runners, driven by `.github/workflows/_tests.yml` against
private inventory repos (e.g. `insatomcat/seapath_inventories_ci`, `seapath-ci/ci-seapath-yocto-inventories`).
A CentOS path (`ci-centos.yml`) still clones the external `seapath/ci` repo, but it has been
unplugged from the main `ci.yml` orchestrator since there is no CentOS runner available; it can be
re-enabled once one exists.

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
