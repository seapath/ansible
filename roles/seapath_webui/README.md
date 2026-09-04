<!--
Copyright (C) 2026 RTE
SPDX-License-Identifier: CC-BY-4.0
-->

# seapath_webui

Deploys the SEAPATH management web UI as a podman quadlet unit, on every
machine the inventory declares.

The service edits the inventory repository and runs these playbooks over SSH,
including against the machine it runs on. It configures no machine itself, so
this role is the only thing that writes to a host on its behalf: the quadlet,
the state directories, and the three Unix groups that grant each role.

The `admin_user` account, when the inventory names one and the machine has it,
is added to `seapath_webui_admin_group`, as the Debian ISO already does
at installation. A machine without that account is left alone: `root` is an
administrator of the web UI in any case.

## Variables

| Variable | Default | Purpose |
|---|---|---|
| `seapath_webui_enabled` | `true` | Deploy and start. False stops the service and removes the unit, keeping the state |
| `seapath_webui_image` | `docker.io/insatomcat/seapath-webui:latest` | Image reference. `latest` is the tag the ISO installs and preloads. Set it to an exact tag to pin a version, and editing it then applying is how the service is updated |
| `seapath_webui_bind_address` | `{{ ip_addr }}` | Listen address. `auto` resolves the interface carrying the default route, which is what a machine that has never converged boots with |
| `seapath_webui_port` | `8006` | Listen port |
| `seapath_webui_additional_sans` | `ip_addr`, `cluster_ip_addr` | Extra names in the self signed certificate |
| `seapath_webui_admin_group` | `seapath-admin` | Unix group granting the admin role, with the operator and viewer groups beside it |
| `seapath_webui_ansible_user` | `{{ ansible_user }}` | The account the trust targets. Its home is read with `getent` |
| `seapath_webui_state_dir` | `/etc/seapath/webui` | PKI, session secret, SSH keys |
| `seapath_webui_inventory_dir` | `/etc/seapath/inventory` | The inventory repository, which is the audit trail |
| `seapath_webui_data_dir` | `/var/lib/seapath-webui` | Run traces, artefacts, and a collection installed on the node |
| `seapath_webui_cpu_affinity` | computed from `isolcpus` | Housekeeping CPUs. Empty on a machine with no isolated CPU, and the container is left unpinned |
| `seapath_webui_memory_max` | `3G` | `MemoryMax` of the unit, which covers the runs the service drives. Reaching it cuts the run going, so keep it far above the 452 MB measured on four machines. `infinity` lifts it |
| `seapath_webui_restart_delay` | `30` | Seconds between the end of the play and the restart |
| `seapath_webui_image_retention` | `2` | How many versions of the image the machine keeps. `0` keeps everything |
| `seapath_webui_http_proxy` | empty | HTTP proxy for the pull of the image and for the registry the Deployment page reads versions from. Empty is a direct connection |
| `seapath_webui_no_proxy` | `localhost,127.0.0.1` | Reached without that proxy: names, domain suffixes and exact addresses, no CIDR range |

## Behind an HTTP proxy

A site whose machines reach a registry only through a proxy sets
`seapath_webui_http_proxy`, under `all` or per machine:

```yaml
seapath_webui_http_proxy: http://proxy.example:3128
seapath_webui_no_proxy: localhost,127.0.0.1,registry.example
```

The proxy goes to two places. The task pulling the image runs with
`http_proxy`, `https_proxy` and `no_proxy` in its environment, so `podman
pull` goes through it. The quadlet sets the same three in the container, where
the one outbound request is the Deployment page asking the registry which
versions exist. The rest of the machine keeps its own route: apt, the other
containers and the other roles are left alone.

The web UI reads the other machines' exporters on the administration network
and never sends those requests to a proxy, so `seapath_webui_no_proxy` does
not need to list the cluster.

Credentials in the URL end up in the quadlet, which any account on the machine
can read, and in `podman inspect`. A proxy that authenticates by source address
keeps them off the machine.

## The restart is out of band, and that is the point

This role deploys the tool that ran it. On the machine serving the UI, the
container it replaces is the process recording the run: a `state: restarted`
handler would cut `ansible-runner` mid task, the SSH session would die, and the
run would have no result at all.

So the restart is handed to systemd as a transient timer with `systemd-run
--on-active`. The command returns at once, the play reaches its end, the run
writes its own result, and the container is replaced a few seconds later. What
an operator sees is a page that stops answering and comes back on the new
version.

A play that takes longer than `seapath_webui_restart_delay` to finish
still loses the end of its own run on that machine. The web UI reports such a
run as interrupted and says that is what applying this playbook looks like.

The image is pulled by a task rather than by that timer, so a registry the
machine cannot reach fails the run in front of the operator who asked for it. A
site that preloaded the image keeps it: nothing is pulled when the tag is
already present.

## The unit says which role wrote it

This role travels in the image it deploys. The run that installs a version is
played by the version before it, so the new image starts under a unit written
by the previous role, and a second apply is what brings the unit up to date.

The unit carries a signature of this role in `SEAPATH_WEBUI_UNIT_ROLE`, a hash
of `defaults/main.yml`, the template and `vars/main.yml`. The web UI hashes the
same three files, in that order, in the collection it would play, and offers
the second apply when the two differ. Moving what decides the content of the
unit to another file means changing the list on both sides.

## The machine keeps two versions

Every apply adds an image and nothing used to remove one. On a hypervisor whose
root filesystem also holds `/var/lib/containers`, 440 MB per update is a slow
way to fill a disk.

Two rather than one, because that is what a rollback costs. `seapath_webui_image`
is the update lever: going back a version is editing that variable and applying
again, and a substation is not necessarily connected to a registry. Keeping the
previous version on the machine is what makes that lever work offline rather
than in principle.

Three images are kept whatever their age: the one the quadlet now names, the
one the container is running this second, and the one tagged `latest`. That
last one is the image the ISO preloads so a first apply with no route to a
registry finds something to start, and reclaiming it would quietly take away
the fallback this role's own default depends on.

The removal runs where the deferred restart puts it: at that moment the
container still runs the previous image and the new one is present and unused,
so what a rollback needs and what is running are the same two images. `podman`
refuses to remove an image a container holds, and that refusal is tolerated
rather than forced, because it is the safety net under the whole step.

An image is matched both by its repository and by its
`org.opencontainers.image.title` label. The repository alone is not enough: on
a site left on the default `latest`, pulling again moves that name onto the new
image and leaves the old one with no name at all, so a retention written on
repositories would find nothing to remove while the machine filled up. The
label survives the untagging.

## What this role never does

It does not create the `ansible` account. That account comes from the SEAPATH
image carrying the site key, and the web UI appends its own key to its
`authorized_keys` in order to reach even this machine. A machine missing it was
not installed from a SEAPATH image, and inventing a home directory for a user
nobody created would be a second problem rather than a recovery.

It does not delete the state directories when disabled. They hold the trust
material and the inventory repository.
