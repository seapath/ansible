# Configure Physical Machine Role

This role applies the SEAPATH prerequisites for any physical machine (hypervisor or observer).

## Requirements

No requirement.

## Role Variables

| Variable                       | Type        | Comments                                                                                                                             |
|--------------------------------|-------------|--------------------------------------------------------------------------------------------------------------------------------------|
| extra_sysctl_physical_machines | String      | Custom systctl configuration separate by new spaces                                                                                  |
| extra_kernel_modules           | String list | List of Kernel modules to load when booting                                                                                          |
| admin_user                     | String      | Administrator Unix username                                                                                                          |
| logstash_server_ip             | String      | Address IP of the logstash server                                                                                                    |
| pacemaker_shutdown_timeout     | String      | Custom timeout for stopping the systemd Pacemaker service. Time is a seconds, but support the min suffix to use minutes.Default 2min |
| chrony_wait_timeout_sec        | String      | Custom timeout for stopping the systemd Chrony service. Time is a seconds, but support the min suffix to use minutes.Default 180     |
| configure_physical_machine_disable_swap | Bool | Turn the swap off, comment its fstab entries and mask `swap.target`. Default `true`. |
| configure_physical_machine_tmp_size | String | Size of `/tmp` when it is a tmpfs, in fstab and on the mounted filesystem. Default `1G`, empty to leave it as is. |
| configure_physical_machine_shm_size | String | Size of `/dev/shm`, in fstab and on the mounted filesystem. Default `2G`, empty to leave it as is. |
| configure_physical_machine_distro_extra_modules | String list | List of distro specific kernel modules to load during boot |
| configure_physical_machine_initramfs | String | The initramfs tool used by the distribution. Can be `initramfs-tools` or `dracut`. Do not set if the initramfs shouldn't be configured. |

## RAID root on LVM (initramfs-tools)

Since lvm2 2.03.15 the udev rules only activate complete volume groups, so a root LV on RAID would not boot with a dead disk. The role installs the initramfs-tools script `local-block/lvm2`, which activates the incomplete VGs in degraded mode once 2/3 of the root delay (`max(30, rootdelay)` seconds) is spent and the root device is still missing. A healthy machine never reaches it.

## Example Playbook

```yaml
- hosts: cluster_machines
  roles:
    - { role: seapath_ansible.configure_physical_machine }
```

## Swap and tmpfs

With swap, the kernel can page out the memory of any process that did not lock it, real-time ones included, so the role turns the swap off. It comments the swap entries of `/etc/fstab`, masks `swap.target` and leaves the swap volume in place. To get the swap back, set `configure_physical_machine_disable_swap` to `false`, uncomment the entries and unmask `swap.target`.

Without swap a tmpfs cannot be reclaimed: its files hold RAM until they are deleted. The role therefore sizes `/tmp` (only when it is a tmpfs; a `/tmp` on disk is left alone) and `/dev/shm` in `/etc/fstab`, keeping their other mount options, and remounts them with that size. It fails before any change to them if one already holds more than its new size.
