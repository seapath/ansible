# Deploy metrics proxy Role

This role deploys one TLS reverse proxy per node, nginx as a Podman quadlet
container unit under `/etc/containers/systemd/`, in front of the Prometheus
exporters `deploy_prometheus_exporters` and `cephadm` deploy.

The proxy reaches those exporters on `127.0.0.1` and serves each of them on
its own path of a single TLS endpoint, `/metrics/<job>`. Turning it on with
`deploy_metrics_proxy_enabled` also moves the exporters to the loopback: both
`deploy_prometheus_exporters_listen_address` and
`cephadm_prometheus_listen_address` read that variable to decide where they
bind.

## What this is for

A hypervisor of a cluster exposes seven HTTP endpoints on its administration
address, all in the clear and unauthenticated: node-exporter (9100),
libvirt-exporter (9177), seapath-exporter (9184), podman-exporter (9882),
ha_cluster_exporter (9664), smartctl-exporter (9633) and the Ceph mgr
`prometheus` module (9283). Among other things, 9100 serves the textfile
metrics of the node: the cores each VM thread is pinned on, the PTP status,
the LVM layout. That is how the machine is built and run, readable by anyone
who reaches the administration network.

Configuring TLS on each exporter is the alternative, and it does not work:
node-exporter and podman-exporter support `--web.config.file` through the
Prometheus exporter-toolkit, the others support it unevenly or not at all, and
none of them is configured for it here. One proxy in front means one
certificate to deploy and rotate, one TLS policy to audit, and one port.

The proxy forwards bytes. Each exposition reaches Prometheus exactly as its
exporter wrote it, each exporter stays its own Prometheus job with its own
`up`, and nothing on the node parses, merges or caches a metric.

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
- `deploy_prometheus_exporters` deployed on the same host, normally in the same
  play (`playbooks/seapath_setup_prometheus_exporters.yaml`)

## Certificates

Nothing has to be provided: without `deploy_metrics_proxy_tls_cert` and
`deploy_metrics_proxy_tls_key`, the node signs its own certificate, valid ten
years, with the address it is served on in the `subjectAltName`. The run prints
its SHA-256 fingerprint, which is what an operator pins on the Prometheus side.
A certificate within `deploy_metrics_proxy_tls_renew_before_days` of expiry is
replaced on the next run, and the proxy restarted.

Point the two variables at a certificate of the site PKI to replace it. The
role then copies those and signs nothing.

Either way, what TLS alone buys is confidentiality: anyone who reaches the
administration network and accepts the certificate still reads the metrics.
`deploy_metrics_proxy_tls_client_ca` is what turns it into access control,
and it works with the self-signed server certificate too.

## Role Variables

| Variable | Required | Type | Default | Comments |
|---|---|---|---|---|
| `deploy_metrics_proxy_enabled` | No | Boolean | `false` | Deploy the proxy, and move the exporters to the loopback |
| `deploy_metrics_proxy_image` | No | String | pinned nginx image | Proxy image, pinned to a reviewed version |
| `deploy_metrics_proxy_listen_address` | No | String | `"{{ ip_addr \| default(ansible_host) }}"` | Address the single endpoint is served on |
| `deploy_metrics_proxy_listen_port` | No | Integer | `9464` | Port of the single endpoint |
| `deploy_metrics_proxy_tls_cert` | No | String | undefined | Server certificate, path on the Ansible machine; the node signs its own without it |
| `deploy_metrics_proxy_tls_key` | No | String | undefined | Server key, path on the Ansible machine |
| `deploy_metrics_proxy_tls_self_signed` | No | Boolean | `true` | Sign a certificate on the node when none is given |
| `deploy_metrics_proxy_tls_self_signed_days` | No | Integer | `3650` | Validity of the certificate the node signs |
| `deploy_metrics_proxy_tls_renew_before_days` | No | Integer | `30` | Replace a certificate this close to expiry |
| `deploy_metrics_proxy_tls_client_ca` | No | String | undefined | CA client certificates are verified against, i.e. mutual TLS |
| `deploy_metrics_proxy_tls_min_version` | No | String | `"1.2"` | Minimum accepted TLS version, `1.2` or `1.3` |
| `deploy_metrics_proxy_read_timeout` | No | String | `8s` | How long the proxy waits for an exporter before answering 504 |
| `deploy_metrics_proxy_exporters` | No | List | from the inventory groups | Exporters to serve |
| `deploy_metrics_proxy_serve_ceph` | No | Boolean | true on `cluster_machines` | Serve the Ceph mgr `prometheus` module |
| `deploy_metrics_proxy_cpu_affinity` | No | String | computed | Housekeeping CPUs; empty means the complement of `isolcpus` |
| `deploy_metrics_proxy_cpu_quota` | No | String | `25%` | `CPUQuota` of the unit |
| `deploy_metrics_proxy_nice` | No | Integer | `5` | `Nice` of the unit |
| `deploy_metrics_proxy_manage_services` | No | Boolean | `true` | Start the unit and restart it on changes |
| `deploy_metrics_proxy_register_essential_services` | No | Boolean | `true` | Publish the service for cukinia tests |

Ports and job names are in `vars/main.yml` (`deploy_metrics_proxy_target_map`).
An exporter absent from that map fails the run rather than silently becoming
unreachable once the exporters have moved to the loopback.

## Example inventory

```yaml
# group_vars/all.yml
deploy_metrics_proxy_enabled: true
```

That is enough: each node signs its own certificate. A site with a PKI gives
its own instead, and requires a client certificate from the scraper:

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
ones of the table above. A node that does not run an exporter answers 404 on
its path, and one whose exporter is down answers 502, so both show up as a
down target exactly as they did before the proxy.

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

## What it costs

- **A component to follow.** nginx is pinned here, and raising it is a
  reviewed change with the CVE watch that comes with it. The slim image holds
  nginx and its core modules, nothing else.
- **CPU on a real-time machine.** One worker, pinned to the housekeeping CPUs,
  quota'd and reniced. It forwards a handful of scrapes per interval and keeps
  no state between them.
- **A single point for the node's observability.** A proxy that is down makes
  every job of the node go down at once. It is registered as an essential
  service so cukinia tests report it.

What it does not cost is startup ordering: an exporter that is not up yet
answers 502 through the proxy, which Prometheus reports as that job being down
and retries, so the unit is ordered behind nothing but the network.
