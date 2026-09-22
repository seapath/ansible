# Deploy metrics proxy Role

This role deploys one TLS reverse proxy per node, nginx as a Podman quadlet
unit, in front of the Prometheus exporters that `deploy_prometheus_exporters`
and `cephadm` deploy. Without it, each exporter answers in the clear on its own
port of the administration address.

`deploy_metrics_proxy_enabled` moves the exporters to `127.0.0.1` and serves
each of them on its own path of a single TLS port. Each exporter stays its own
Prometheus job, and its metrics are forwarded unchanged.

| Path | Exporter | Loopback port |
|---|---|---|
| `/metrics/node` | node-exporter | 9100 |
| `/metrics/ceph` | Ceph mgr `prometheus` module | 9283 |
| `/metrics/ha` | ha_cluster_exporter | 9664 |
| `/metrics/seapath_custom_exporter` | seapath-exporter | 9184 |
| `/metrics/libvirt_exporter` | libvirt-exporter | 9177 |
| `/metrics/podman_exporter` | podman-exporter | 9882 |
| `/metrics/smartctl` | smartctl-exporter | 9633 |

A node serves only the paths of the exporters it runs. Any other path answers
404, and a path whose exporter is not answering yet answers 502.

## Requirements

- Podman with quadlet/systemd container support
- `openssl` on the node, when it signs its own certificate
- `deploy_prometheus_exporters` deployed on the same host, in the same play
  (`playbooks/seapath_setup_prometheus_exporters.yaml`), which orders the two
  roles as described below

## Turning it on and off

Set `deploy_metrics_proxy_enabled` and run
`playbooks/seapath_setup_prometheus_exporters.yaml`, which orders the two roles
so that each exporter stays reachable, on the administration address or
through the proxy.

On a cluster, run `playbooks/cluster_setup_cephadm.yaml` next, in both
directions: the `cephadm` role is what moves the Ceph mgr `prometheus` module.
Until then `/metrics/ceph` answers 502 after turning the proxy on, and the
module stays on the loopback after turning it off.

The role looks for the proxy image before changing anything, and pulls it when
it is missing. An offline machine needs it loaded under the exact name
`deploy_metrics_proxy_image` gives.

## Certificates

Without `deploy_metrics_proxy_tls_cert` and `deploy_metrics_proxy_tls_key`, the
node signs its own certificate, and the run prints its SHA-256 fingerprint. A
self-signed certificate is replaced on the next run when it is within
`deploy_metrics_proxy_tls_renew_before_days` of its expiry, or when
`deploy_metrics_proxy_listen_address` changed.

TLS alone encrypts the metrics: anyone who reaches the administration network
can still read them. Set `deploy_metrics_proxy_tls_client_ca` to accept only
the scrapers that present a certificate signed by that CA. It works with a
self-signed server certificate too.

## Role Variables

| Variable | Required | Type | Default | Comments |
|---|---|---|---|---|
| `deploy_metrics_proxy_enabled` | No | Boolean | `false` | Deploy the proxy, and move the exporters to the loopback |
| `deploy_metrics_proxy_image` | No | String | pinned nginx image | Proxy image, pinned to a reviewed version |
| `deploy_metrics_proxy_listen_address` | No | String | `"{{ ip_addr \| default(ansible_host) }}"` | Address the single endpoint is served on |
| `deploy_metrics_proxy_listen_port` | No | Integer | `9464` | Port of the single endpoint |
| `deploy_metrics_proxy_tls_cert` | No | String | undefined | Server certificate, path on the Ansible machine. Goes with `deploy_metrics_proxy_tls_key` |
| `deploy_metrics_proxy_tls_key` | No | String | undefined | Server key, path on the Ansible machine |
| `deploy_metrics_proxy_tls_self_signed` | No | Boolean | `true` | Sign a certificate on the node when none is given |
| `deploy_metrics_proxy_tls_self_signed_days` | No | Integer | `3650` | Validity of the certificate the node signs |
| `deploy_metrics_proxy_tls_renew_before_days` | No | Integer | `30` | Replace a certificate this close to expiry |
| `deploy_metrics_proxy_tls_client_ca` | No | String | undefined | CA client certificates are verified against, i.e. mutual TLS |
| `deploy_metrics_proxy_tls_min_version` | No | String | `"1.2"` | Minimum accepted TLS version, `1.2` or `1.3` |
| `deploy_metrics_proxy_read_timeout` | No | String | `8s` | How long the proxy waits for an exporter before answering 504 |
| `deploy_metrics_proxy_exporters` | No | List | from the inventory groups | Exporters to serve |
| `deploy_metrics_proxy_serve_ceph` | No | Boolean | true on `cluster_machines` | Serve the Ceph mgr `prometheus` module |
| `deploy_metrics_proxy_cpu_affinity` | No | String | the CPUs outside `isolcpus` | CPUs the proxy may use |
| `deploy_metrics_proxy_cpu_quota` | No | String | `25%` | `CPUQuota` of the unit |
| `deploy_metrics_proxy_nice` | No | Integer | `5` | `Nice` of the unit |
| `deploy_metrics_proxy_manage_services` | No | Boolean | `true` | Start the unit and restart it on changes |
| `deploy_metrics_proxy_register_essential_services` | No | Boolean | `true` | Publish the service for cukinia tests |

Ports and job names are in `vars/main.yml` (`deploy_metrics_proxy_target_map`).
The run fails on an exporter that map does not know.

## Example inventory

```yaml
# group_vars/all.yml
deploy_metrics_proxy_enabled: true
```

Each node then signs its own certificate. With certificates from a site PKI,
and a client certificate required from the scraper:

```yaml
deploy_metrics_proxy_tls_cert: /etc/seapath-pki/siteA/{{ inventory_hostname }}.crt
deploy_metrics_proxy_tls_key: /etc/seapath-pki/siteA/{{ inventory_hostname }}.key
deploy_metrics_proxy_tls_client_ca: /etc/seapath-pki/siteA/prometheus-ca.crt
```

Then:

```bash
ansible-playbook playbooks/seapath_setup_prometheus_exporters.yaml
```

## On the Prometheus side

Each exporter stays its own job. Behind the proxy, a job scrapes port 9464
over HTTPS on the path of the table above, and presents a client certificate
when `deploy_metrics_proxy_tls_client_ca` is set. For `node`:

```yaml
scrape_configs:
  - job_name: node
    scheme: https
    metrics_path: /metrics/node
    tls_config:
      # The CA of the site PKI, or the certificates the nodes signed
      # themselves, see below.
      ca_file: /etc/prometheus/seapath-ca.crt
      # What deploy_metrics_proxy_tls_client_ca asks for.
      cert_file: /etc/prometheus/prometheus.crt
      key_file: /etc/prometheus/prometheus.key
    static_configs:
      - targets: ["192.0.2.11:9464", "192.0.2.12:9464"]
    relabel_configs:
      # Every job of a node reaches the same address and port. Keeping the
      # instance the exporter had when it was scraped directly keeps the
      # identity of the series across the move.
      - source_labels: [__address__]
        regex: "(.+):9464"
        target_label: instance
        replacement: "${1}:9100"
```

The other jobs change the path, and the port of the `instance` rule, to the
ones of the table above.

Deploy the role on a node first, then point its targets at the proxy: in
between, the exporters of that node are on the loopback and its targets are
down.

[PROMETHEUS.md](../seapath_alloc/PROMETHEUS.md) has the scrape configuration
of a SEAPATH site, and a `proxy: "true"` label that moves its nodes behind the
proxy one at a time: see
[its proxy section](../seapath_alloc/PROMETHEUS.md#behind-the-per-node-metrics-proxy).

### Pinning self-signed certificates

Without a site PKI, each node signs its own certificate, and `ca_file` is the
concatenation of those certificates. Prometheus accepts a self-signed
certificate listed there as its own trust anchor. The run of this role prints
each fingerprint; collected from the Prometheus host, the certificates are
checked against those fingerprints before they are trusted:

```bash
: > seapath-ca.crt.new
for ip in 192.0.2.11 192.0.2.12; do
  cert=$(timeout 5 openssl s_client -connect "$ip:9464" </dev/null 2>/dev/null | openssl x509 2>/dev/null) \
    || { echo "$ip: no proxy"; continue; }
  echo "$cert" >> seapath-ca.crt.new
  echo "$ip: $(echo "$cert" | openssl x509 -noout -fingerprint -sha256)"
done
mv seapath-ca.crt.new /etc/prometheus/seapath-ca.crt
```

The bundle is rebuilt whenever a node gets a new certificate: reinstallation,
or renewal near expiry. Prometheus refuses the whole configuration when
`ca_file` is missing or holds no certificate. Until the first node is behind
the proxy, leave `ca_file` out; `insecure_skip_verify: true` keeps the traffic
encrypted during a migration without checking who answers.
