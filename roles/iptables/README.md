# Iptables Role

This role configures load iptables rules.

Rules should be defined in iptables-save/iptables-restore format.

The role only deploys IPv4 rules.

## Requirements

No requirement.

## Role Variables

Rules can be defined in a file with `iptables_rules_path` or in an Ansible template with `iptables_rules_template_path`. Do not use both variables at the same time.

| Variable                     | Required | Type   | Default | Comments                                                                                                                        |
|------------------------------|----------|--------|---------|---------------------------------------------------------------------------------------------------------------------------------|
| iptables_rules_path          | no       | String |         | Path in the Ansible machine to a file containing IPv4 iptables rules in iptables-save/iptables-restore format                   |
| iptables_rules_template_path | no       | String |         | Path in the Ansible machine to an Ansible template file containing IPv4 iptables rules in iptables-save/iptables-restore format |
| iptables_backend             | no       | String | `auto`  | How the rules are applied: `auto`, `iptables` or `nftables`, see below                                                          |
| iptables_register_essential_services | no | Bool | `true` | In nftables mode, declare nftables.service to the Cukinia tests                                                            |

## Backends

The rules are always deployed to `/etc/iptables/rules.v4`, which stays the
file to edit.

- `iptables`: the role loads them with `iptables-restore`, and
  netfilter-persistent loads them at boot.
- `nftables` (Debian only, needs the nftables package): the role writes their
  nftables translation to `/etc/nftables.conf`, which nftables.service loads at
  boot instead of netfilter-persistent. The rules of `/etc/iptables/rules.v6`,
  when the host has that file, are translated too. The role fails if a rule has
  no translation. Read the loaded rules with `nft list ruleset`: `iptables -L`
  cannot.
- `auto`: `iptables`, except on a Debian host whose kernel lacks an extension
  the rules use, which gets `nftables`. The Debian 7.x kernels lack the NAT
  targets (MASQUERADE, SNAT, DNAT). The host goes back to `iptables` when its
  kernel accepts the rules again.

## Example Playbook

```yaml
- name: Configure Iptables
  hosts: cluster_machines
  roles:
    - { role: seapath_ansible.iptables }
```
