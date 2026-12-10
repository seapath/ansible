# Deploy VMs on standalone Seapath Role

Deploy all VMs on the inventory group *VMs* on a SEAPATH hypervisor.
This role do not deploy any VM in cluster mode.

## Requirements

No requirement.

## Role Variables

| Variable                                   | Required | Type   | Default                    | Comments                                                                                                                                |
|--------------------------------------------|----------|--------|----------------------------|-----------------------------------------------------------------------------------------------------------------------------------------|
| deploy_vms_standalone_qcow2tmpuploadfolder | No       | String | "/tmp"                     | Hypervisor directory to store VM disks temporarily while VMs are beeing created                                                         |
| deploy_vms_standalone_disk_pool            | No       | String | "/var/lib/libvirt/images"  | Directory to store VM disks on the hypervisor                                                                                           |
| deploy_vms_standalone_disk_copy            | No       | Bool   | true                       | Set true to copy the VM disk from the Ansible machine before created                                                                    |
| deploy_vms_standalone_vms_disks_directory  | No       | String | ""                         | Ansible machine directory used as fallback disk source: VMs without `vm_disk` use `<dir>/<vm>.qcow2` (or `.img.gz` with `disk_extract`) |
| deploy_vms_standalone_guests               | No       | List   | `standalone_VMs`, or `VMs` | The guests this role loops over. See below                                                                                              |

The role uses the "VMs" group of the inventory. All members of this group will be deployed according to member's variable described below.
The Ansible member inventory host name will be used as VM name.

### Which guests the role deploys

The role deploys the members of the `VMs` group. When one inventory holds both
a cluster and a standalone machine, declare `standalone_VMs` and `cluster_VMs`
as children of `VMs` to say which guest belongs to which deployment:

```yaml
VMs:
  children:
    cluster_VMs:
      hosts:
        myClusterVM:
          vm_template: "../templates/vm/guest.xml.j2"
          vm_disk: "../files/guest.qcow2"
    standalone_VMs:
      hosts:
        myLocalVM:
          vm_template: "../templates/vm/guest.xml.j2"
          vm_disk: "../files/guest.qcow2"
```

Ansible lists the hosts of a child group under the parent, so `groups['VMs']`
stays the union of both and the plays that configure the guests themselves
(`seapath_setup_main.yaml`, `seapath_setup_hardening.yaml`) are unchanged. A
flat `VMs` group with no children behaves as before: the role falls back to the
whole group.

| *member*  variable | Required | Type   | Default | Comments                                                                                                                                                                                                                                                                                                                                                                 |
|--------------------|----------|--------|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| vm_disk            | No       | String or Dict |         | Path to the VM disk in `qcow2` or `img.gz` (raw gzip compressed) format on the Ansible machine, or a URL (`http`/`https`/`ftp`/`ftps`) fetched directly on the target; for `disk_extract` VMs it must point to the `img.gz` file. To verify the disk after staging, use the dict form `{path: <path or URL>, sha256: <hex>}`; one or more of `sha512`/`sha384`/`sha256` may be given, the strongest is used (for `disk_extract` VMs the checksum of the compressed `img.gz` file). A URL requires a checksum. Either `vm_disk` or the `deploy_vms_standalone_vms_disks_directory` fallback must provide a source. |
| additional_disk    | No       | List of String or Dict |  | Additional disks to give to the VM. Each entry uses the same format as `vm_disk` (a path string, or a dict with `path` plus checksum keys; a URL requires a checksum) and may add the optional naming keys `autogenerate_disk_file_name` (boolean) and `label` (letters, digits, `_` and `-`). A disk is staged under the file name of its source; set `autogenerate_disk_file_name: true` to stage it as `<vm>_<label>.<ext>` instead, so VMs sharing a source image get their own copy. `label` is then required; without `autogenerate_disk_file_name` it is ignored. The disks are attached as vdb, vdc, ... in list order. |
| vm_template        | Yes      | String |         | Path of the VM Libvirt XML file on the ansible machine. Warning, this must be a templated (jinja2) XML file                                                                                                                                                                                                                                                              |
| force              | No       | Bool   | false   | Replace the VM if a VM with the same name is already deployed                                                                                                                                                                                                                                                                                                            |
| disk_extract       | No       | Bool   | false   | Set to true if the disk is in `img.gz` (raw gzip compressed) format                                                                                                                                                                                                                                                                                                      |
| enable             | No       | Bool   | true    | Enable and start the VM after creating it                                                                                                                                                                                                                                                                                                                                |

Here is an example of the structure for the VM inventory:

```yaml
VMs:
  hosts:
    myVM:
      vm_template: "../templates/vm/guest.xml.j2"
      vm_disk: "../files/guest.qcow2"
      force: true
      [...]
```

The same VM with its disk fetched from a remote location instead (a checksum is mandatory for a URL):

```yaml
VMs:
  hosts:
    myVM:
      vm_template: "../templates/vm/guest.xml.j2"
      vm_disk:
        path: "https://images.example.com/seapath/guest.qcow2"
        sha256: "<sha256 hex digest of guest.qcow2>"
      additional_disk:
        - "../files/data.qcow2"
        - path: "https://images.example.com/seapath/data2.qcow2"
          sha256: "<sha256 hex digest of data2.qcow2>"
          autogenerate_disk_file_name: true
          label: "drivers"
      force: true
      [...]
```

## Configure the guest with cloud-init

A VM can be configured on first boot with [cloud-init](https://cloudinit.readthedocs.io/)
by adding a `cloud_init` mapping to its inventory entry. When present, this role
builds a NoCloud seed image (via the `cloud_init_seed` role), copies it to the
disk pool and attaches it to the VM (an extra `vdz` disk in `guest.xml.j2`);
cloud-init inside the guest applies it on first boot.

Requirements:
- The base VM image must ship cloud-init.
- `cloud-localds` (Debian/Ubuntu package `cloud-image-utils`) must be installed
  on the Ansible controller.

Every key of the `cloud_init` mapping is passed through as a `#cloud-config`
`user-data` key, except the reserved keys `hostname`, `instance_id`, `network`
and `user_data_file`. See the `cloud_init_seed` role README for the full
reference and an example.

## Use a templated libvirt XML file

The `vm_template` variable point toward a jinja2 templated XML file.
If writing your own templated xml file, all the vm member variables are accessible using the `vm` variable. Ex : `"{{ vm.vm_disk }}"`
You can find an example of templated XML file in templates/vm/guest.xml.j2.

### Additional disks in a custom template

`vm.additional_disk` holds the sources of the additional disks (control node paths, URLs or dicts with checksum and naming keys, see below), not the files the VM runs on. For every VM that defines `additional_disk`, the role sets `vm.standalone_additional_disks`: a list of strings with one staged file name per `additional_disk` entry, in the same order. Each name is relative to the disk pool (`deploy_vms_standalone_disk_pool`): the file name of the source (for a URL the last path segment), or `<vm>_<label>.<ext>` (`<ext>` taken from the source) when the entry sets `autogenerate_disk_file_name: true`. For example

```yaml
additional_disk:
  - /srv/images/scada.qcow2
  - path: https://mirror.example.com/data-v2.qcow2
    sha256: "0123..."
    autogenerate_disk_file_name: true
    label: historian
```

on the VM `vm1` yields

```yaml
standalone_additional_disks:
  - scada.qcow2
  - vm1_historian.qcow2
```

A template attaches them the way `guest.xml.j2` does:

```jinja
{% for file in vm.standalone_additional_disks %}
<disk type="file" device="disk">
   <driver name="qemu" type="qcow2"/>
   <source file="/var/lib/libvirt/images/{{ file }}"/>
   <target dev="vd{{ 'bcdefghijklmnop'[loop.index0] }}" bus="virtio"/>
</disk>
{% endfor %}
```

### Use the templated XML file guest.xml.j2

This templated XML file offers default behaviors and configurations to launch VMs on SEAPATH. It is mostly used for CI and demonstration on SEAPATH.
It can be a good starting point if you plan to deploy your VM on SEAPATH, however, for any production setup, it is recommended to create your own XML file.
Below is a list of the VMs member variables that can be used with this XML file. None of these variables are required.

| Member variable | Derived variable | Type            | Default   | Comments                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
|-----------------|------------------|-----------------|-----------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| uuid            |                  | Integer         | random    | Libvirt UUID of the VM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| description     |                  | String          | Test VM   | Libvirt description of the VM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| autostart       |                  | Bool            | true      | Set the VM to autostart on hypervisor boot                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| memory          |                  | Integer         | 2048      | RAM of the VM in MiB                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| additional_disk |                  | List of String or Dict |           | Input variable from the inventory, see the role variables above. Available to the template, but templates should use the normalized `standalone_additional_disks` instead. |
| standalone_additional_disks |       | List of strings |           | Set by the role, not from the inventory: one staged file name per `additional_disk` entry, in the same order, relative to the disk pool. This template attaches them as vdb, vdc, ... in list order. See "Additional disks in a custom template". |
| vm_features     |                  | List of strings |           | List of vm features to enable. Possible values are "rt", "isolated", "secure-boot", "dpdk", "memballoon", "graphic-console", "windows"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
|                 | rt               |                 |           | Enable real time tweaks (priority, cgroup, scheduler, etc ...). Depends on `cpuset`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
|                 | isolated         |                 |           | Pin vCPU to hypervisor CPUs. Depends on `cpuset`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
|                 | secure-boot      |                 |           | Enable secure boot. Works only with EFI firmware                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
|                 | dpdk             |                 |           | Connect the VM to a DPDK OVS bridge port. Depends on `dpdk`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
|                 | memballoon       |                 |           | Enable memory ballooning for the VM.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
|                 | graphic-console  |                 |           | Add a graphic console (VNC) with video and tablet input to the VM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
|                 | windows          |                 |           | Tune the VM for a Windows guest: Hyper-V enlightenments, `hypervclock` and an explicit CPU topology. With `rt`, the `<cpu>` element comes from `rt`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| legacy_bios     |                  | Bool            | false     | Use legacy BIOS firmware instead of EFI                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| graphics_listen |                  | String          | 127.0.0.1 | Address on which the VNC server listens. Depends on `graphic-console` in `vm_features`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| cpuset          |                  | List of int     |           | List of hypervisor CPU cores to use in the case of an isolated/RT VM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| emulatorpin     |                  | Integer         |           | Hypervisor CPU on which to pin the QEMU thread running the VM. If not set, the thread is not pinned.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| nb_cpu          |                  | Integer         | 1         | Number of vCPU for the VM. Fallback to `cpuset` size if defined.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| sriov           |                  | List of strings |           | List of SRIOV pools to use.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| pci_passthrough |                  | List of dict    |           | List of dictionaries defining devices to passthrough to the VM. Each entry must contain:                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
|                 | domain           | Integer         |           | PCI domain of the device                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
|                 | bus              | Integer         |           | PCI bus of the device                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|                 | slot             | Integer         |           | PCI slot of the device                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
|                 | function         | Integer         |           | PCI function of the device                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
|                 | guest_address    | Dict            |           | Optional guest address. `bus` selects the pcie-root-port to attach to, pinning where the guest sees the device across redeploys.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| bridges         |                  | List of dicts   |           | List of Linux bridges to use. Each entry must define:                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|                 | name             | String          |           | Name of the bridge to connect to                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
|                 | mac_address      | String          |           | Mac address of the virtual NIC of the VM on this bridge                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
|                 | rx_queue_size    | Integer         |           | Size of virtio receive ring for each queue (optional)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|                 | guest_address    | Dict            |           | Optional guest address, same keys as in `pci_passthrough`. Pins the NIC's pcie-root-port so the guest keeps its adapter identity.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ovs             |                  | List of dicts   |           | List of OVS ports to use. Each element must contain:                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
|                 | ovs_port         | String          |           | OVS port to use for this interface                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
|                 | mac_address      | String          |           | Mac address of this interface                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
|                 | rx_queue_size    | Integer         |           | Size of virtio receive ring for each queue (optional)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| dpdk            |                  | List of dicts   |           | List of Open vSwitch ports on which to enable dpdk. Depends on `dpdk` in `vm_features`. Each element must contain:                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
|                 | ovs_port         |                 |           | OVS port on which to enable DPDK                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
|                 | cpu_nb           |                 |           | Hypervisor CPU to use for this port (100% of the cpu time will be used)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

#### Windows guests

`windows` in `vm_features` enables the Hyper-V enlightenments and `hypervclock`, which
let the guest read time from the Hyper-V reference TSC page instead of trapping out to
the ACPI PM timer, and it declares an explicit CPU topology. Without one libvirt gives
each vCPU its own socket, and Windows client editions cap the socket count at two, so
the remaining vCPUs stay unused. `hypervclock` requires `<hyperv mode="custom">`, and
`migratable="on"` keeps live migration available by excluding `invtsc`. `rt` and
`windows` can be set together: the enlightenments and `hypervclock` still apply, and
only the `<cpu>` element comes from `rt`. That definition omits `migratable="on"`, so
the virtual CPU may keep features that block live migration.

#### Pinning a device to a fixed guest PCI address

`guest_address.bus` names the `pcie-root-port` a device attaches to. libvirt and QEMU
use a device's `bus` value only to match it with the controller carrying the same
`index`, never as an address in its own right, so `bus: "0x06"` reads as "attach to
controller index 6" — it is not the bus number the guest firmware later enumerates.
The value is read as hexadecimal, like `slot` and `function`, and rendered back in the
canonical `0x` form, so `"10"` names port 16 and not port 10. The template declares
that controller with an explicit address:

    slot     = 2 + (index - 1) // 8
    function = (index - 1) % 8

Eight root ports fit in a slot, so index 6 is `00:02.5`, index 8 is `00:02.7` and
index 9 rolls over to `00:03.0`. The mapping is one to one and independent of
everything else in the VM, which is especially important on Windows: device identity
in the guest depends on this parent address. A Windows PCI instance ID ends in the
parent's DevFn, `(slot << 3) | function`, so `00:02.5` yields `…&0&0015`.

Left unpinned, libvirt hands out the next free root port at define time, and adding
or removing any other device re-parents everything after it. A passed-through serial
card then looks like new hardware and its COM ports are renumbered; a virtual NIC
loses the network configuration bound to it.

The bus number the guest reports is not pinned by this and stays firmware-assigned —
a legacy-PCI bridge, such as the one the `i6300esb` watchdog pulls in, shifts it.

**WARNING:** Only PCIe devices can be pinned. A legacy-PCI device does not fit into a
`pcie-root-port` at all: libvirt inserts a `pcie-to-pci-bridge` for it and bumps the
requested bus number by one while doing so, so a pin on such a device silently does
not hold.

## Example Playbook

```yaml
- hosts: cluster_machines
  roles:
    - { role: seapath_ansible.deploy_vms_standalone }
```
