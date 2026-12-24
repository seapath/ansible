# seapath_alloc

Deploys the SEAPATH CPU allocation system on hypervisor nodes.

The allocation system manages a pool of isolated CPU cores (`isolcpus=` kernel
parameter) and distributes them across four categories of actors: virtual
machines, containers, NIC IRQ threads, and third-party real-time processes.
All actors share the same pool and cannot double-allocate the same core.
Threads already pinned to isolated cores by other means are counted as
occupied too.

## Requirements

- libvirt 10.4.0 or later, for VM threads left unpinned to stay off the
  isolated cores (see [ARCHITECTURE.md](ARCHITECTURE.md#requirements)).
- PyYAML on the hypervisor (`python3-yaml` on Debian, `python3-pyyaml` on
  CentOS and OracleLinux, `python3-PyYAML` on SLES). The role installs it with the `package-install` tag and fails
  if it is missing.

## Role variables

| Variable | Default | Description |
|----------|---------|-------------|
| `seapath_alloc_strategy` | `spreading` | Allocation strategy written to `/etc/seapath/alloc.yaml`. Valid values: `spreading`, `packing`, `repacking`. See [Allocation strategies](#allocation-strategies) below. |

## How the pool works

The pool's state is derived from two sources that are combined at every
allocation request:

| Source | What it tracks |
|--------|----------------|
| Kernel `/proc` and `/sys` | affinities of every userspace thread pinned to isolated cores (VMs, but also a quadlet with `CPUAffinity=` or a tool started with `taskset`), NIC MSI-IRQ affinities |
| `/run/seapath/alloc/claims.json` | Container and third-party process claims |

There is no daemon. Every tool reads the pool state fresh on each invocation
under an exclusive `flock` on `/run/seapath/alloc/.lock`, so concurrent starts
(two VMs migrating in simultaneously) are safe. When a VM stops, its threads
leave `/proc` and its cores are free again, with no release step.

Claims in `claims.json` self-heal: an entry whose PID is no longer present in
`/proc`, or now belongs to another process (the claim records its start
time), is silently dropped the next time the pool is read: no explicit
release is needed after a crash.

### Isolation levels

| Level | Cores allocated | HT sibling |
|-------|-----------------|------------|
| `exclusive_logical` | 1 logical core | stays in the pool: another actor may get it |
| `exclusive_physical` | 1 logical core | reserved and left idle |
| `none` | none (left unpinned; runs on housekeeping cores) | n/a |

### Shared-core slots (colocation)

`exclusive_*` means alone on the core: the RT priority never arbitrates
between actors, and a whole core is wasted on actors that use very little CPU
(an IRQ thread, an emulator). A **slot** is a named group of isolated cores
that several actors share, each with its own scheduler and priority:

- the **first** actor referencing the name allocates the slot's cores through
  the normal isolation paths (`isolation` then describes the *slot's* level,
  default `exclusive_logical`; the usual degradation chain applies);
- **later** actors referencing the same name run on the same cores without
  consuming anything from the pool;
- the slot's cores stay busy for every normal allocation, and the slot
  expires automatically once no live actor occupies any of its cores.

How a slot comes into existence depends on whether the actor moves:

- **Mobile actors** (VM thread groups, containers, `seapath-run` processes)
  migrate between cluster nodes, so their cores cannot be decided per-node in
  advance: their slots are **allocated from the pool** at first reference, as
  described above.
- **Fixed actors** (NIC IRQs: the NIC is local to the server, its IRQs exist
  from boot to shutdown) have no placement problem to solve: the operator
  already chose the core in the inventory. They **declare** their slot on
  that core (`slot=<name>:<cpu>` in `nic-irq-affinity.conf`); the IRQ pinning
  itself never depends on seapath-alloc, the declaration only opens the door
  for joiners.

The rule of thumb: **the fixed actor publishes its position, mobile actors
join it by name**, never the reverse.

**`count` and `slot` compose**: `count` sizes the shared core group, `slot`
names and publishes it. A `count` group without a `slot` (the historical
`vhost`/`iothread` form below) is an *anonymous private slot*: same shared
cpuset, but scoped to that thread group of that VM, joinable by nobody, and
needing no entry in `slots.json` (with no joiners, liveness from `/proc`
suffices). Adding `slot:` to the same spec makes that group public:

**Mind the mode switch**: either key (`slot` or `count`) moves the spec from
*exclusive per-thread* mode to *shared group* mode, and the two modes have
opposite defaults. Without both keys, each thread of the group gets its own
core (maximum isolation, the safe RT default). With `slot:` and no `count`,
the group defaults to **one** core: writing `vhost: {slot: x}` on a VM with
four vhost threads puts all four on a single core. Sharing is the point of a
slot, so its default is the minimum footprint: say `count: N` if the group
needs more room. `count` itself always means the same thing: the size of the
shared core group.

```yaml
vhost:
  slot: fastpath   # 2-core slot created here…
  count: 2
  scheduler: FIFO
  priority: 1      # …and joinable by any other actor as slot:fastpath
```

Slot names are **host-global**: the same name in a VM profile, a quadlet, a
`seapath-run` call or `/etc/nic-irq-affinity.conf` designates the same cores.
That is the coordination mechanism, and it is what makes clusters work with
no per-node configuration in the profiles: `slot: sv0` in a VM's RBD metadata
resolves on whichever node the VM lands on, to *that node's* `sv0` (e.g. the
core declared by its local NIC). The flip side: generic names copy-pasted
between unrelated profiles will colocate them by accident. Pick explicit
names.

Attributes (`isolation`, `count`) are fixed when the slot is created. Within
one allocation round (one VM profile), every spec referencing the slot
co-defines it (size is the largest `count` requested, isolation the
strongest), so the internal expansion order (vcpus → emulator → vhost) does
not matter: `vhost: {slot: x, count: 2}` sizes the slot even though the
emulator referencing `x` is allocated first. Across rounds (another VM,
another actor), the slot already exists: a joiner asking for more
(`exclusive_physical` on an `exclusive_logical` slot, more cores) joins as-is
with a logged warning. If the slot's creation fell
back to housekeeping, the slot is not persisted and each member degrades
individually.

Two canonical use cases:

```yaml
# VM profile: emulator in TS and vhost in FIFO/1 on the same single core
emulator:
  slot: housework
  scheduler: OTHER
vhost:
  slot: housework
  scheduler: FIFO
  priority: 1
```

```bash
# Share the core of eth0's IRQs (declared as slot=sv0:14 in
# /etc/nic-irq-affinity.conf) below the FIFO/50 irq threads:
seapath-run sv-proc slot:sv0 FIFO 10 -- /usr/bin/sv-consumer -i eth0
```

Anything may join a slot, including vCPUs: the logic is fully generic.
Risky combinations are never refused, but they are logged and exported as
`seapath_alloc_slot_warning_info` metrics:

| Reason | Pattern |
|--------|---------|
| `equal_rt_priority` | two distinct actors with the same FIFO/RR priority: neither preempts the other, mutual starvation is possible |
| `rt_priority_ge_irq` | a FIFO/RR member at priority ≥ 50 shares the slot with NIC IRQs (irq threads run FIFO/50): interrupt handling can starve |
| `vcpu_shared` | a vCPU shares the slot: preempting a guest CPU while its kernel holds a spinlock can stall the guest (RCU, soft lockups) |

The full rationale behind these choices (creation follows actor mobility,
one global namespace, creator-fixed attributes, never refuse but always warn,
observed membership) is documented in
[ARCHITECTURE.md](ARCHITECTURE.md#shared-core-slots-model-and-rationale).

### Fallback hierarchy

When a requested level cannot be satisfied the allocator degrades gracefully rather than aborting the VM:

| Requested | Fallback 1 | Fallback 2 |
|-----------|-----------|-----------|
| `exclusive_physical` | `exclusive_logical`: RT isolation preserved, HT sibling not reserved | housekeeping: no RT isolation |
| `exclusive_logical` | (none) | housekeeping: no RT isolation |

A group with `count` that gets only part of its cores keeps them (an
`exclusive_physical` group first tops the missing ones up with logical cores).

Each degradation is logged to `/var/log/seapath/alloc.log` with its severity:

- warning, RT isolation preserved with less than asked: `"degraded to exclusive_logical"`, `"only N/M ... available"`.
- error, no RT isolation: `"falling back to housekeeping"`, or an unknown isolation in the profile. A `FIFO` or `RR` policy is then dropped to `OTHER`: an RT thread among Ceph, corosync and the kworkers could starve them, with only RT throttling as a guard.

Both are recorded by `record_fallback()` and increment the `seapath_alloc_allocation_fallbacks_total` Prometheus counter.

## Deployed files

| Path | Purpose |
|------|---------|
| `/usr/lib/seapath/seapath_alloc/` | Python package (topology, pool, allocator, ...) |
| `/usr/bin/seapath-alloc` | CLI status tool |
| `/usr/bin/seapath-qemu-hook` | libvirt hook entry point |
| `/usr/bin/seapath-container-pin` | Pin a systemd service to an isolated core |
| `/usr/bin/seapath-container-unpin` | Release the pin for a systemd service |
| `/usr/bin/seapath-container-napi` | Give a container's veth one writer of its packet rings: its NAPI thread |
| `/usr/bin/seapath-run` | Launch a third-party binary on an isolated core |
| `/etc/libvirt/hooks/qemu.d/10-seapath-pinning` | Symlink → seapath-qemu-hook |
| `/etc/seapath/alloc.yaml` | Host-wide settings (`allocation_strategy`) |

libvirt only discovers hook scripts when its QEMU daemon starts (`virtqemud`
on OracleLinux, `libvirtd` elsewhere). When the hook is first registered, the
role restarts whichever of them is running; running VMs keep running. Under
Pacemaker, a `VirtualDomain` monitor that runs during the restart falls back
to checking the QEMU process, but a start, stop or migration at that moment
can fail: deploy the role before the VMs, or with the cluster in maintenance
mode.

## Use cases

### 1. Virtual machines (libvirt hook)

The hook `/etc/libvirt/hooks/qemu.d/10-seapath-pinning` is called automatically
by libvirt on every VM start and migration.

Pinning is configured per VM by a profile stored as Ceph RBD image metadata
under the key `_seapath_alloc` on its system disk: the RBD image named
`system_<vm>` (the vm_manager naming), or else the first RBD disk of the
domain. The profile travels with the disk, so a VM
migrating to another node is re-allocated there against that node's own
topology, with nothing to configure per node.

**From the inventory (recommended).** Set `seapath_alloc` in the VM's
host variables; `deploy_vms_cluster` passes it to `vm_manager`, which writes
the RBD metadata at VM creation and propagates it on clone:

```yaml
# host_vars/myvm.yaml
seapath_alloc: |
  version: 1
  vcpus:
    isolation: exclusive_physical
    scheduler: FIFO
    priority: 90
  emulator:
    isolation: exclusive_logical
    scheduler: FIFO
    priority: 50
  vhost:
    isolation: exclusive_logical
    scheduler: FIFO
    priority: 50
```

The profile is written in the inventory, like every other VM setting, and RBD
carries it.

**In standalone mode.** A standalone VM's disk is local and carries nothing,
so the same `seapath_alloc` variable is written by `deploy_vms_standalone`
to a file on the host instead:

```
/etc/seapath/alloc.d/<vm name>.yaml
```

The profile itself is identical: only the carrier differs, and the hook, the
pool and the allocator behave exactly the same. The file is deployed with the
VM and removed when the variable disappears from the inventory.

**Directly on an existing cluster VM.** The same profile, in a file, can be
set or updated on a VM that already exists, without redeploying it:

```bash
vm-mgr set-seapath-alloc -n myvm profile.yaml
vm-mgr get-seapath-alloc -n myvm
```

The VM picks up the new profile at its next start or migration.

**Do not set both a profile and a static `cpuset` on the same VM.** With
`cpuset` in the inventory and a profile in place, libvirt applies the XML
`<cputune>` at VM start and the hook re-pins afterwards: the profile wins, but
the inventory then describes something other than what runs. Pick one per VM.

Static pinning stays fully supported and is not deprecated. It is the simpler
answer when a VM needs fixed, documented core numbers, for instance to satisfy
an acceptance procedure that names them. A statically pinned VM also takes part
in the pool without any cooperation: occupancy is read from `/proc` for every
QEMU thread, whoever pinned it, so its cores are counted as busy and will never
be handed to a container or an operator tool.

The hook looks for the profile in this order:

| # | Source | Used by |
|---|--------|---------|
| 1 | RBD image metadata `_seapath_alloc` | cluster VMs; travels with the disk across nodes |
| 2 | `/etc/seapath/alloc.d/<vm>.yaml` | standalone VMs; written by Ansible on the host |
| 3 | built-in all-none | any VM with neither |

RBD wins when both exist, so a leftover local file on one node cannot override
a profile that is meant to follow the VM.

If no profile is found, all thread groups run on housekeeping cores with no RT
scheduling (`isolation: none, scheduler: OTHER`). This is the intended
behaviour for non-RT VMs: no configuration is needed to leave a VM unpinned,
and a VM pinned by a static `<cputune>` block in its XML keeps exactly that.
Setting a profile on a VM that also has `<cputune>` pins makes the profile
win, with a warning in the log: use one or the other.

If the profile cannot be read (Ceph unreachable, unreadable file, invalid YAML), the VM starts
unpinned and the hook logs an error.

The hook acts on `started/begin`, which libvirt sends for a normal start and
on the destination host of a live migration. It always exits 0: if pinning
fails the VM starts anyway and the error is logged to
`/var/log/seapath/alloc.log`.

#### Profile key defaults

All keys are optional. Missing keys are filled according to these rules, applied
in order:

1. **Absent group** (`iothread`, `vhost`, ...): equivalent to writing the group
   with an empty body: all sub-keys filled from the built-in defaults below.
2. **Isolation without scheduler**: if `isolation` is anything other than `none`
   and `scheduler` is not specified, `scheduler` defaults to `FIFO` (non-none
   isolation implies RT intent). A `slot` reference without an explicit
   `isolation` implies `isolation: exclusive_logical` (a slot always has
   isolated cores to share; `isolation: none` with a slot is a warning and the
   slot is ignored).
3. **RT scheduler without priority**: if `scheduler` is `FIFO` or `RR` and
   `priority` is not specified, `priority` defaults to `1` (minimum valid RT
   priority, which avoids a `chrt` failure).
4. **OTHER / BATCH**: `priority` is always forced to `0` regardless of what is
   written.

Values are validated when the profile is read: `isolation` and `scheduler` are
case-insensitive and an RT priority outside 1-99 is clamped. An unknown
`scheduler` is logged as an error and replaced by `OTHER`; an unknown
`isolation` is logged as an error and leaves the group unpinned on `OTHER`,
reported as a hard fallback.

Built-in values (applied before the rules above):

| Sub-key | Built-in default |
|---------|-----------------|
| `isolation` | `none` |
| `scheduler` | `OTHER` |
| `priority` | `0` |

Practical examples:

```yaml
# Only isolation specified → scheduler inferred as FIFO, priority as 1
vcpus:
  isolation: exclusive_physical

# Only scheduler specified → priority inferred as 1
emulator:
  scheduler: FIFO

# Explicit priority always wins
vhost:
  isolation: exclusive_logical
  scheduler: FIFO
  priority: 50
```

#### Per-vCPU profiles

vCPUs can be configured uniformly (one dict for all) or individually (list
indexed by vCPU number, last entry repeated for any remainder). The vCPU
number is the one QEMU gives the thread (`CPU <n>/KVM`):

```yaml
vcpus:
  - isolation: exclusive_physical   # vCPU 0: RT
    scheduler: FIFO
    priority: 90
  - isolation: none                  # vCPUs 1+: housekeeping
    scheduler: OTHER
    priority: 0
```

#### Allocation strategies

The strategy is set host-wide via the `seapath_alloc_strategy` Ansible variable
(written to `/etc/seapath/alloc.yaml`).  It applies to both VM thread groups
and `seapath-run` / container claims.

| Strategy | Behaviour |
|----------|-----------|
| `spreading` | one thread per physical core first, whatever the sibling numbering (default; best HT noise isolation) |
| `packing` | fill both HT siblings before using the next physical core |
| `repacking` | spreading, but compacts existing VMs' logical threads into half-used pairs first to free physical pairs when an `exclusive_physical` allocation is requested and no free pair is available |

Set the strategy in your inventory:

```yaml
# group_vars/hypervisors.yml
seapath_alloc_strategy: repacking
```

Or per host:

```yaml
# host_vars/node1.yml
seapath_alloc_strategy: packing
```

### 2. Containers (systemd quadlets)

Use `seapath-container-pin` and `seapath-container-unpin` from `ExecStartPost=`
and `ExecStopPost=` in the quadlet unit file:

```ini
[Container]
Image=...

[Service]
ExecStartPost=seapath-container-pin %p exclusive_logical FIFO 80
ExecStopPost=-seapath-container-unpin %p
```

`seapath-container-pin <service> <isolation> <scheduler> <priority>`

`<isolation>` also accepts `slot:<name>[:<isolation>]` to join a named
shared-core slot instead of consuming a dedicated core (same grammar as
`seapath-run`), and `exclusive_logical:<n>` or `exclusive_physical:<n>` for
`n` cores of that level: a container whose application places its own
threads among several cores, such as a relay with a real-time core and a
best-effort one, reads them with `sched_getaffinity` once it is pinned. The
repacker never moves such a container, whose threads would lose the places
the application gave them.

`<isolation>` may also name groups, `<group>=<isolation>,...` with the
scheduler `APP`, each isolation as above or a slot: a container whose
application runs its real-time threads on a whole core and its other
threads on a core shared with its peers asks
`rt=exclusive_physical,be=slot:relay-be`. Each group is a claim of its own,
labelled `<service>/<group>` and of kind `quadlet-group`, which the repacker
never moves. The container is placed on the cores of all its groups, and
those of each are written in `/run/seapath-alloc/groups/<service>/groups`,
a line `<group> <cores>` each, for the application to read (the quadlet
mounts that directory read only, makes it and removes the previous file
before the start). `seapath-container-unpin` releases every group and
removes the file.

- Allocates one isolated core via the pool, or `n`.
- Confines the container (Podman's `libpod-payload-*` sub-cgroup) to that
  core, and conmon and systemd's `.control` to the housekeeping cores, by
  writing `cpuset.cpus` at each level and the affinity of each thread.
- Applies the scheduling policy to every thread of the container, including
  those it started before the pin. conmon keeps SCHED_OTHER.
- With the scheduler `APP`, applies no policy: the application gives each of
  its threads its own, which is what a container running a real-time engine
  next to an agent that must stay in SCHED_OTHER needs. It then needs
  `CAP_SYS_NICE` and `Ulimit=rtprio=<priority>`.
- A service without a `libpod-payload-*` sub-cgroup is pinned as a whole:
  every thread of its cgroup tree gets the core and the policy.

Rationale in [ARCHITECTURE.md](ARCHITECTURE.md), data flow 2.

`seapath-container-unpin <service>` releases the claim.

The service name may be given with or without the `.service` suffix.

#### One writer for a container's packet rings

```ini
ExecStartPost=-seapath-container-napi %N pbf@be
```

`seapath-container-napi <service> <interface>[@<group>]...`

The kernel writes each received frame into an `AF_PACKET` ring
(`TPACKET_V2`) in the context of the frame's sender. On PREEMPT_RT that
sender may lose its CPU between taking a slot of the ring and marking it
ready, and a reader that reads the ring in order waits for it. Behind a veth
pair that sender may be an ordinary thread: a VM's vhost, or an Open vSwitch
handler re-injecting a frame its kernel datapath had no flow for. Preempted
there, it holds back every frame written after it.

For each interface, in the network namespace of the container of the
service, `seapath-container-napi` waits up to 30 s for it to be up and one
end of a veth pair whose other end is in the same namespace (the pair the
application makes, `mac0` and `pbf` below), turns its GRO on and the
TSO and GSO of its peer off, makes its NAPI threaded, then gives the NAPI
thread `SCHED_FIFO` 51, above the FIFO/50 IRQ threads, on the cores of the NIC
IRQs (`/etc/nic-irq-affinity.conf`). A sender then only queues its frame on
the veth, and that kernel thread alone writes the rings of the interface.

The same thread also takes the sending work off the application. The NAPI
thread of an interface does the work of every frame the interface receives,
and on the end of the pair the application sends from (`pbf` receives what it
sends on `mac0`), that is the work of each send past the veth: the
`tc` filter, the bridge, the copies to the other containers and VMs of the
node. The application's thread then only queues its frame. This matters to a
relay that reads its process bus and sends its GOOSE in the same thread: on a
test node (2026-12-23), a send that took 490 to 570 us there made the next read
of the bus late, about once an hour per relay. With the NAPI of `pbf` threaded,
no run of that thread lasted 200 us in 12 h, against 42 on the relay left as it
was.

`<interface>@<group>` puts the NAPI thread of that interface on the cores of
a group of the container, read from the groups file of
`seapath-container-pin` (`/run/seapath-alloc/groups/<service>/groups`,
waited for up to 30 s): `pbf@be` on the relay's best-effort core, away from the
NIC IRQ cores, whose IRQ threads would otherwise share them with it. A group
missing from the file, or one that fell back to the housekeeping cores,
leaves the thread on its cores, and the tool says so.

It does so only with a veth module fixed against the lost NAPI wake-up of
PREEMPT_RT, whose `/sys/module/veth/version` starts with `veth-napi-rt`. With
the stock module a sender preempted between marking the NAPI scheduled and
waking its thread leaves the interface's later frames undelivered until
something else wakes it: the interface then keeps delivering in the sender's
context, and the tool says so. A kernel update that brings back the stock
module therefore brings back that delivery, without failing anything.

What it could not do is said in the unit's journal and stops nothing; called
again on a running container, it does the same again.

### 3. NIC IRQ threads

The `configure_nic_irq_affinity` role deploys a monitor daemon
(`nic-irq-monitor.sh`) that pins NIC MSI-IRQ threads to the CPU configured in
`/etc/nic-irq-affinity.conf` whenever a managed interface comes up.

An interface's value may be a static CPU list, or `slot=<name>:<cpu>`: the
CPU comes from the inventory and is pinned unconditionally, exactly like a
static value, but the daemon additionally informs seapath-alloc
(`seapath-alloc slot <name> --cpus <cpu>`) that a slot exists on that core,
so other actors can join it by name later. Pinning never depends on
seapath-alloc being installed or the pool having room: worst case the slot
is not registered and only the colocation opportunity is lost.

The slot registration only marks the cores busy; NIC IRQ occupancy itself is
still tracked **passively**: the pool reads the affinity of each NIC IRQ on
every invocation (`/proc/irq/<n>/effective_affinity_list`, or
`smp_affinity_list` when the kernel does not expose the effective one) and
treats the isolated cores of an IRQ routed only to isolated cores as
occupied, with no explicit registration step. An IRQ left on its default
all-CPUs affinity occupies nothing.

Only IRQs belonging to a physical NIC (enumerated via
`/sys/class/net/*/device/msi_irqs/`) are counted. Kernel-managed MSI IRQs
(NVMe, xHCI, ...) that the driver subsystem may route to isolated CPUs under
`isolcpus=managed_irq` are excluded deliberately.

This means that once the monitor daemon pins a NIC queue to an isolated core,
that core is automatically unavailable to VMs and containers without any
coordination between the two roles.

### 4. Third-party processes (seapath-run)

For any binary that cannot be modified, use `seapath-run` as a wrapper:

```bash
seapath-run <label> <isolation> <scheduler> <priority> -- <command> [args...]
```

`<isolation>` also accepts `slot:<name>[:<isolation>]` to join a named
shared-core slot (see [Shared-core slots](#shared-core-slots-colocation)).

`seapath-run`:
1. Allocates cores from the pool and registers the claim under `label`.
2. Applies `taskset -cp` and `chrt` to itself.
3. Launches `command` as a child process. The child inherits CPU affinity and
   RT scheduling automatically via `fork`/`exec` — no modification to the
   binary is required.
4. On child exit (or SIGTERM/SIGINT, which are forwarded to the child),
   releases the claim.

The command must stay in the foreground (`Type=simple` in a systemd unit): a
command that forks into the background makes `seapath-run` release the claim
at once while the daemon keeps the cores. A FIFO or RR request that finds no
free isolated core is refused (exit 1) rather than run as OTHER on the
housekeeping cores.

Example — IEC 61850 Sampled Values publisher:

```bash
seapath-run sv-sim exclusive_logical FIFO 80 -- \
    /usr/bin/sv-simulator -i eth0
```

Exits with the child's exit code. Signal-terminated children produce exit code
`128 + signal_number` (standard shell convention), and a command that cannot
be started gives 127 (not found) or 126 (not executable).

## Checking pool state

```bash
seapath-alloc status
```

Prints a table of all currently occupied isolated cores and the actor holding
each one (VM name, container service name, IRQ number, or claim label), plus
the active slots with their members. A process pinned to isolated cores
without seapath-alloc (a quadlet with `CPUAffinity=`, a tool started with
`taskset`) holds its cores too and is listed as `pinned`, `<comm>[<pid>]`.

Other subcommands:

| Subcommand | Purpose |
|------------|---------|
| `claim --label <l> [--isolation ...[:N]] [--scheduler ...] [--priority N] [--slot NAME] [--target-pid PID] [--no-apply]` | Register a claim manually (what `seapath-container-pin` and `seapath-run` use internally). The claim belongs to `--target-pid`, by default the parent of the command (the shell that then `exec`s the workload), and lapses with it; a label held by another live process is refused |
| `release --label <l>` | Release a claim |
| `slot <name> --cpus LIST` | Declare a shared-core slot on operator-chosen cores so other actors can join it by name (never fails, conflicts are logged). The slot is `exclusive_logical`: the HT siblings stay in the pool |
| `spread [--dry-run]` | Move threads out of shared HT pairs into fully-free pairs (inverse of repacking compaction) |
| `export` | Write the Prometheus textfile (run by the systemd timer) |

## Log output

The libvirt hook writes to `/var/log/seapath/alloc.log` (rotated weekly via
`/etc/logrotate.d/seapath-alloc`). Container pin/unpin and `seapath-run` write
to stderr (captured by journald when run from a systemd unit).

## Prometheus monitoring

For the Prometheus scrape configuration needed to feed the cluster-wide
dashboard (file-based service discovery, required `cluster`/`nodename`
labels, one job per exporter), see [PROMETHEUS.md](PROMETHEUS.md).

### Textfile collector

The role deploys a systemd timer (`seapath-alloc-export.timer`) that runs
`seapath-alloc export` every 15 seconds and writes
`/var/lib/prometheus/node_exporter/seapath-alloc.prom` in Prometheus textfile
format.  Configure your Prometheus node_exporter with
`--collector.textfile.directory=/var/lib/prometheus/node_exporter` (the default
for most packages) to pick it up automatically.

```bash
systemctl status seapath-alloc-export.timer   # check timer state
systemctl start seapath-alloc-export.service  # force an immediate run
journalctl -u seapath-alloc-export            # exporter logs
```

### Grafana dashboard

Import `roles/seapath_alloc/files/grafana-seapath-alloc.json` into
Grafana (Dashboards → Import). Both dashboards draw their CPU map with the
[Vega panel](https://grafana.com/grafana/plugins/akdor1154-vega-panel/)
plugin (`akdor1154-vega-panel`), to install first. The dashboard shows:

- **Pool Overview**: free cores, free pairs, active VM/IRQ/claim counts,
  fallback counter, metrics age (all with colour thresholds)
- **CPU Map**: colour-coded per-CPU grid, one cell per logical CPU
  grouped by physical core (green=free, blue=vm, orange=irq,
  teal=quadlet, pink=run, purple=claim, brown=pinned, dark red=reserved,
  gold=slot, yellow-orange=irq_slot (a slot whose members include NIC
  IRQs), gray=housekeeping).  The tooltip adapts to the cell: slot cells list
  each member with its scheduler and priority, other cells show the
  actor, thread group, scheduler and priority when set.  The legend
  gutter also displays the slot warnings (a green `none` when the
  colocations are clean) and the soft/hard fallback counters, so the
  map alone gives the full picture.
- **VM Threads**: one row per QEMU thread with VM name, kernel comm,
  CPU(s), scheduler and RT priority
- **NIC IRQs**: interface, IRQ range, CPU
- **Claims**: label, CPU, scheduler, priority, PID
- **Allocation Failures**: rate graph + last-fallback context panel

A cluster-wide variant, `grafana-seapath-alloc-cluster.json`, shows one CPU
map per node (repeated panels, `cluster`/`nodename` template variables).
Its gutter additionally carries the list of VMs running on the node and
a per-node health block (RAM, disk and swap usage, failed systemd units)
with the usual colour thresholds. The swap line shows how full the swap
is but takes its colour from the swap-in plus swap-out rate over 5
minutes (orange from 1 page/s, red from 256 pages/s): pages swapped out
during an old peak stay there until read again, so a full swap on an
idle node is no alarm. A node without swap, the default set by
`configure_physical_machine`, reads `Swap: n/a`. The first row only
keeps the cluster-wide indicators (Ceph, Corosync, Pacemaker). It requires the
`cluster` and `nodename` labels on every scraped target; see
[PROMETHEUS.md](PROMETHEUS.md) for the scrape configuration.

### Exported metrics

**Summary gauges** (for alerting rules):

| Metric | Type | Description |
|--------|------|-------------|
| `seapath_alloc_isolated_cpus` | gauge | Total isolated CPUs on the node |
| `seapath_alloc_free_logical_cpus` | gauge | Free isolated logical cores |
| `seapath_alloc_free_physical_pairs` | gauge | Free isolated physical core pairs |
| `seapath_alloc_actors{type}` | gauge | Active actor count by type (`vm`, `irq`, `claim`) |
| `seapath_alloc_occupied_cpus{type}` | gauge | Occupied isolated CPUs by actor type |
| `seapath_alloc_vm_threads{vm}` | gauge | Pinned thread count per running VM |
| `seapath_alloc_slots` | gauge | Active named shared-core slots |
| `seapath_alloc_slot_members{slot}` | gauge | Actors currently sharing each slot's cores |
| `seapath_alloc_active_fallbacks{severity}` | gauge | Actors **currently** running degraded: `severity=hard` (housekeeping, no RT isolation) or `severity=soft` (exclusive_logical instead of physical, RT preserved); auto-expires when the process exits |
| `seapath_alloc_active_fallback_info{label,group,requested,severity}` | gauge | One series per currently degraded actor (info metric, value=1) |
| `seapath_alloc_allocation_fallbacks_total` | counter | Cumulative degradation events (hard + soft) since last reset |
| `seapath_alloc_last_fallback_timestamp_seconds` | gauge | Timestamp of the most recent degradation event |
| `seapath_alloc_last_fallback_info{label,group,requested,severity}` | gauge | Context of the most recent degradation event (info metric) |
| `seapath_alloc_scrape_timestamp_seconds` | gauge | Timestamp when the timer last wrote the file |

**Detailed per-entity metrics** (for the Grafana CPU map):

| Metric | Type | Description |
|--------|------|-------------|
| `seapath_alloc_cpu_detail{cpu,isolated,ht_pair,ht_sibling,state,slot,member_count,members,label,group,scheduler,priority}` | gauge | One series per CPU, full topology and occupancy context; `state` ∈ `free\|vm\|irq\|quadlet\|run\|claim\|pinned\|reserved\|slot\|irq_slot\|housekeeping`. A core belonging to a slot always has `state=slot` (or `irq_slot` when the members include NIC IRQs), because a single label/group pair cannot represent several colocated actors: `label` names the slot and `members` summarises the colocated actors with their scheduler/priority. The per-member series live in `slot_member_info` |
| `seapath_alloc_vm_thread_info{vm,thread,tid,cpu,scheduler,priority}` | gauge | One series per QEMU thread pinned on isolated cores |
| `seapath_alloc_irq_info{iface,irq_range,cpu}` | gauge | One series per NIC/IRQ group pinned on isolated cores |
| `seapath_alloc_claim_info{label,cpu,scheduler,priority,pid}` | gauge | One series per active claim (container or seapath-run process) |
| `seapath_alloc_slot_member_info{slot,kind,label,group,cpu,scheduler,priority}` | gauge | One series per slot member: the full arbitration picture of each shared core |
| `seapath_alloc_slot_warning_info{slot,reason}` | gauge | One series per risky colocation pattern (see [Shared-core slots](#shared-core-slots-colocation)) |

Fallback state persists across reboots in
`/var/lib/seapath/alloc/fallbacks.json`.

**Host real-time tuning** (`seapath_rt_*`, written by `conformance.py`):

The metrics above say what the isolated cores are *doing*. These say what the
machine was *tuned as*, which `prometheus-node-exporter` publishes nowhere:
the tuned profile, the boot parameters, the RT throttling window, the hugepage
pools, SMT, transparent hugepages, the interrupt affinities and ACPI. They ride
in the same textfile, on the same timer, under the same `node` job.

With every node scraped, the tuning of a whole cluster can be held against its
inventory from one place, and a drift (a profile selected but installed
nowhere, for one) becomes an alerting rule.

| Metric | Type | Description |
|--------|------|-------------|
| `seapath_rt_tuned_info{profile,source,installed}` | gauge | The configured tuned profile (`/etc/tuned/active_profile`, never the running daemon's). `installed=0` means the profile is named but installed nowhere, so nothing is tuning the machine, which `tuned-adm active` does not tell you |
| `seapath_rt_kernel_cmdline_info{cmdline}` | gauge | The kernel command line, verbatim. Carries `isolcpus` **as requested**, which `/sys/devices/system/cpu/isolated` cannot show: the two differ on a machine converged and never rebooted |
| `seapath_rt_sched_rt_runtime_us` | gauge | Runtime an RT task may use per period. `-1` disables throttling, which is what the realtime profile sets |
| `seapath_rt_sched_rt_period_us` | gauge | The throttling period |
| `seapath_rt_hugepages_total{size_kb,node}` | gauge | Hugepages reserved. `node` is empty for the machine-wide pool and carries the NUMA node number otherwise: a guest pinned to one socket draws from that socket's pool, so the right total with an empty node is a guest that fails to start |
| `seapath_rt_hugepages_free{size_kb,node}` | gauge | Hugepages still free, same labels; a pool whose free count cannot be read has no sample |
| `seapath_rt_transparent_hugepages_info{enabled,defrag}` | gauge | Anything but `never` leaves khugepaged compacting memory in the background, which an isolated CPU does not escape |
| `seapath_rt_smt_info{control}` | gauge | The SMT control the machine exposes (`on`, `off`, `forceoff`, `notsupported`, ...), empty on a kernel built without one (`CONFIG_HOTPLUG_SMT`) |
| `seapath_rt_smt_active` | gauge | 1 when two threads share a core's execution units, so an isolated CPU is only isolated if its sibling is idle or isolated too |
| `seapath_rt_acpi_present` | gauge | 1 when the firmware exposes ACPI. Nothing here measures an SMI: they are invisible to the kernel by construction, and `hwlatdetect` is what measures them |
| `seapath_rt_irqs_total` | gauge | Interrupts the machine has a descriptor for |
| `seapath_rt_irqs_on_isolated_cpus` | gauge | Interrupts delivered to an isolated CPU, whether or not they have fired there yet: their effective affinity where the kernel exposes it (`isolcpus=managed_irq` steers a managed interrupt off the isolated CPUs its mask still names), their requested one otherwise. The NIC interrupts pinned there on purpose are counted too |
| `seapath_rt_nic_irqs_pinned_to_isolated_cpus` | gauge | Among them, the physical NIC interrupts confined to isolated CPUs: the shape `configure_nic_irq_affinity` gives on purpose |
| `seapath_rt_irq_on_isolated_info{irq,name,cpus,nic}` | gauge | One series per such interrupt, naming the device behind it; `nic="1"` for a NIC interrupt confined to isolated CPUs. At most 8 are described, none when no interrupt reaches an isolated CPU; the gauge above always carries the true count |

Two conventions the consumers rely on, both asserted by the test suite:

- **An info family describing a setting is published even when the reading
  came back empty.** An empty `profile` label means "read, and there is
  none"; an absent `seapath_rt_tuned_info` means "this node runs a collector
  too old to publish the block". Those are different faults with different
  fixes, and a consumer can tell them apart.
- **A numeric gauge is omitted when it could not be read**, never defaulted,
  because every value it could carry is a legitimate one: `-1` is a correctly
  tuned `sched_rt_runtime_us`, and a hugepage pool of `0` is a real answer.

Nothing in this block is a verdict. Whether a value is right for a given
machine depends on what that machine's inventory declares, which this collector
does not have: it reports what it read, and whoever holds the inventory decides
what it means.

### Recommended alerting rules

```yaml
groups:
  - name: seapath_alloc
    rules:
      - alert: SeapathAllocPoolExhausted
        expr: seapath_alloc_free_logical_cpus == 0
        for: 2m
        labels:
          severity: warning
        annotations:
          summary: "No free isolated logical cores on {{ $labels.instance }}"
          description: >
            All isolated logical cores are occupied. New VMs or containers
            will run on housekeeping cores without RT guarantees.

      - alert: SeapathAllocNoPhysicalPairs
        expr: seapath_alloc_free_physical_pairs == 0
        for: 2m
        labels:
          severity: warning
        annotations:
          summary: "No free isolated physical pairs on {{ $labels.instance }}"
          description: >
            No full physical core pair is available. VMs requesting
            exclusive_physical isolation will fall back to housekeeping.

      - alert: SeapathAllocFallback
        expr: increase(seapath_alloc_allocation_fallbacks_total[5m]) > 0
        labels:
          severity: critical
        annotations:
          summary: "RT allocation fallback on {{ $labels.instance }}"
          description: >
            At least one VM or process could not get isolated cores and is
            running without RT guarantees. Check /var/log/seapath/alloc.log
            for details.

      - alert: SeapathRtProfileNotInstalled
        expr: seapath_rt_tuned_info{installed="0"} == 1
        for: 5m
        labels:
          severity: warning
        annotations:
          summary: "tuned profile installed nowhere on {{ $labels.instance }}"
          description: >
            {{ $labels.profile }} is selected in /etc/tuned/active_profile but
            no profile of that name is installed, so nothing is tuning this
            machine. tuned-adm active reports the name either way.

      - alert: SeapathAllocMetricsStale
        expr: time() - seapath_alloc_scrape_timestamp_seconds > 120
        labels:
          severity: warning
        annotations:
          summary: "seapath-alloc metrics stale on {{ $labels.instance }}"
          description: >
            The seapath-alloc-export timer has not run for more than 2 minutes.
            Check: systemctl status seapath-alloc-export.timer
```
