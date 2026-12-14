# Encrypt log flows to Loki with TLS

## Status
Accepted — 2026-11-25. Applied on 2026-11-25 to the 3 Loki instances and to the Alloy clients installed on hosts. **The K3s Alloy DaemonSet was only switched on 2026-12-14** (see "Lessons learned").

## Context
The three Loki instances received logs over unencrypted HTTP on port 3100, across the internal networks (LOGS, K3s and SOC zones). These flows carry system logs, including `auth.log`, and SOC logs (Wazuh). The `observability/alloy` README explicitly described this situation as a network trust boundary, not as transport encryption.

| Instance | Host | IP:port | Clients (before the switch) |
|---|---|---|---|
| loki-01 | lxc-loki-01 | 192.168.2.10:3100 | Alloy on zabbix-bdd-01, zabbix-server-01, zabbix-front-01, notify-01, loki-01 and the Ansible VM; Grafana datasource |
| loki-02 | lxc-loki-02 | 192.168.0.15:3100 | Alloy on kube-worker-01, 02, 04; Alloy DaemonSet of the K3s cluster; Grafana datasource |
| loki-03 | lxc-loki-03 | 192.168.3.13:3100 | Alloy on wazuh-01; Grafana datasource |

Known constraints:
- Loki exposes **a single HTTP listener**: it cannot serve HTTP and HTTPS at the same time. Each Loki therefore switches all at once, and all its clients must follow.
- Alloy retries a send for about 8.5 minutes with the default settings (`max_backoff_retries` at 10, delay from 500 ms to 5 min), **but only on a connection error, a 429 or a 5xx**. On a **400** it drops the batch without retrying (`final error sending batch, no retries left, dropping data`). A client still on `http` talking to a Loki that has moved to TLS gets exactly that 400 ("Client sent an HTTP request to an HTTPS server"). This is the one case where logs are lost.
- The `platform-gitops` repository is public and no secrets mechanism exists: no secret may appear in it.
- The ArgoCD application `alloy` has no automatic sync (see the decision on Loki label conventions): a merge on `main` changes nothing in the cluster until someone does Refresh then Sync.
- pfSense only held public ACME authorities, no internal one.

Other flows examined:
- **Syslog**: no receiver on 514 or 6514 on the machines of the Ansible inventory.
- **Wazuh agents to the manager**: native encryption of the Wazuh protocol, out of scope.

## Decision
1. **Native Loki TLS** (`server.http_tls_config` with `cert_file` and `key_file`) on the three instances. Port 3100 only listens on HTTPS.
2. **Internal CA "Lantern Logs CA"**, created in pfSense (10-year validity). **One server certificate per Loki** (2-year validity), with the DNS name `lxc-loki-0X` and the IP as SANs. On each Loki: `/etc/loki/tls/ca.crt` (0644), `/etc/loki/tls/loki.crt` (0644) and `/etc/loki/tls/loki.key` (root:root 0600). The CA's public certificate is kept on the Ansible VM in `/lantern/tls/ca.crt`. The private keys on the Ansible VM are deleted once the certificates are deployed.
3. **Alloy clients installed on hosts**: the CA is added to the system certificate store (`/usr/local/share/ca-certificates/lantern-logs-ca.crt`, then `update-ca-certificates`). Alloy, written in Go, picks it up automatically: only the URL changes to `https://`.
4. **K3s DaemonSet**: the CA is provided directly in the Alloy configuration, through a `tls_config { ca_pem = "…" }` block in the `endpoint` of `loki.write` (`observability/alloy/values.yaml`). It is a public certificate, harmless in a public repository. No extra ConfigMap. Applied on 2026-12-14 (PR #116, then ArgoCD Sync).
5. **Grafana**: the three Loki datasources move to `https://<ip>:3100`, with the CA pasted in "TLS Settings → Add self-signed certificate".
6. **Server-side TLS only** (the client verifies the server). No mTLS in this iteration.
7. **Switch one Loki at a time**, with a canary first (Loki-03, a single client), then Loki-01, then Loki-02. **Recommended order for each Loki: clients first, Loki second.**
   1. Prepare the clients (CA, URL in `https`, configuration check) and restart them. While the Loki is still on HTTP the connection fails: this is a connection error, so Alloy retries.
   2. Restart the Loki with TLS, within a few minutes (well under 8.5 minutes).
   3. Verify (A.4).

   The opposite order (Loki first, then clients), which was this document's order on 2026-11-25, loses the logs of the gap: a client still on `http` gets a 400 and Alloy drops the batch. The "clients first" order is deduced from Alloy's retry behaviour; it has not yet been proven on a Loki.
8. `loki_servers` in `group_vars/all.yml` moves to `https://`.

## Alternatives considered
- **TLS reverse proxy in front of Loki (nginx, Traefik)**: one more component per instance for a result that Loki's native TLS already provides.
- **mTLS right away**: would require distributing a client certificate to every sender, DaemonSet included, hence managing secrets while `platform-gitops` is public and no mechanism exists. Postponed.
- **Public certificates (ACME)**: unsuitable for hosts reached by private IP or internal name. An internal CA fits better.
- **Stay on HTTP on a trusted network**: the previous situation, rejected.
- **HTTP and HTTPS in parallel to migrate gradually**: impossible with a single listener, hence the instance-by-instance switch.

## Consequences
- Logs are encrypted in transit and the client verifies the identity of the Loki.
- **Certificates expire**: server certificates in November 2028, CA in November 2036. An expired certificate stops log delivery and breaks the Grafana datasources. Renewal is manual.
- **Every new host must have the CA installed** before Alloy first starts, otherwise sending fails with `x509`. Until the `alloy_logging` role handles it, this is a manual step (appendix A.2).
- **Clients are not authenticated**: any machine that can reach port 3100 can push logs.
- The gRPC port 9096 stays unencrypted and listens on all interfaces. Clients do not use it.
- Anything still calling `http://…:3100` (Zabbix checks, scripts) fails.
- Changing the DaemonSet's Alloy configuration still follows the path PR, merge, then manual ArgoCD Sync. **The merge alone is not enough**: that is the step that was missed between 2026-11-25 and 2026-12-14.

## Lessons learned (2026-12-14)
- **Pod logs lost from 2026-11-25 (about 14:38) to 2026-12-14 (12:24).** Loki-02 moved to TLS on 11-25, but the DaemonSet was only synced in ArgoCD on 12-14. In between, pods kept sending over `http`: 400 errors and dropped batches, as Alloy's logs showed (`status=400`). The pod logs of that period are not in Loki-02 and cannot be recovered through Alloy. Host journals (workers, kube-master-03), which go through the Alloy service on each machine, were not affected.
- **What did not catch the problem**: no alert exists on a stopped delivery. Listing the values of a label (`/loki/api/v1/label/<name>/values`) does not prove a client is sending either: it keeps old streams in memory.
- **A reliable check that a client is sending**: a metric query over the last few minutes (appendix A.4), and the count of `status=400` errors in Alloy's logs.
- **Result on 2026-12-14**: after the Sync (12:24), 0 `status=400` errors on the 6 DaemonSet pods, and the metric query returns lines for 12 namespaces (`arc-systems`, `argocd`, `combat`, `database`, `default`, `harbor`, `kube-system`, `leaderboard`, `longhorn-system`, `mongodb`, `rabbitmq`, `wikijs`).

## Open points
- **Detecting a stopped delivery**: no alert today. Idea: a Grafana alert on missing logs per host or per namespace, sent to ntfy.
- **`alloy_logging` role**: install the CA (copy the certificate, `update-ca-certificates`, restart Alloy if the CA changes). `group_vars/all.yml` is already on `https`. On a minimal Debian the role also needs the `gpg` package (`apt_repository` module).
- **Renewal schedule**: issue new server certificates before November 2028.
- **mTLS or client authentication**: requires secrets management.
- **gRPC 9096**: restrict to 127.0.0.1 or filter at the firewall.
- **Tools calling Loki over HTTP**: check the Zabbix checks.
- **`observability/alloy` README**: the "Security constraints" paragraph still describes the endpoint as HTTP (to check after PR #116).
- **kube-worker-03** no longer exists: remove it from `hosts.ini` and check that nothing is left in K3s.
- **Hosts not yet enrolled** (see the decision on Loki label conventions): enrol them directly on HTTPS, with the CA installed first. kube-master-03 has been enrolled since 2026-11-25 (through the role). kube-master-01 and kube-master-02 are not in the Ansible inventory (commented lines in `hosts.ini`): the state of their Alloy is unknown.
- **Pod `alloy-fb7vr`** of the DaemonSet is in CrashLoop: cause to find.
- **Syslog**: pfSense and hosts outside the inventory have not been examined.

---

## Appendix A: procedures

### A.1 Switch a Loki to HTTPS
Prerequisites: `/etc/loki/tls/{ca.crt,loki.crt,loki.key}` deployed on the Loki, and the clients already prepared **and restarted** (A.2, steps 1 to 4): they retry while the Loki is still on HTTP. On the Loki, as root:

```bash
cp -a /etc/loki/config.yaml /etc/loki/config.yaml.bak-tls
sed -i '/^  grpc_listen_port: 9096$/a\  http_tls_config:\n    cert_file: /etc/loki/tls/loki.crt\n    key_file: /etc/loki/tls/loki.key' /etc/loki/config.yaml
diff /etc/loki/config.yaml.bak-tls /etc/loki/config.yaml     # 3 lines added
/usr/local/bin/loki -config.file=/etc/loki/config.yaml -verify-config   # config is valid
systemctl restart loki; sleep 20
wget -qO- --ca-certificate=/etc/loki/tls/ca.crt https://<IP>:3100/ready   # ready
```

Do this restart **less than 8 minutes** after the clients' restart. Then check with A.4.

### A.2 Switch (or enrol) an Alloy client installed on a host
From the Ansible VM (`/lantern/ansible`), with `H` the comma-separated list of hosts:

```bash
# 1. CA into the system store (no impact)
ansible $H -i hosts.ini -b -m copy -a "src=/lantern/tls/ca.crt dest=/usr/local/share/ca-certificates/lantern-logs-ca.crt owner=root group=root mode=0644"
ansible $H -i hosts.ini -b -m shell -a "update-ca-certificates | grep added"

# 2-3. URL in https + validation (does not touch the running Alloy: no restart)
ansible $H -i hosts.ini -b -m shell -a "cp -a /etc/alloy/config.alloy /etc/alloy/config.alloy.bak-tls && sed -i 's#http://<IP>:3100#https://<IP>:3100#' /etc/alloy/config.alloy && /usr/bin/alloy validate /etc/alloy/config.alloy && grep -n 'https' /etc/alloy/config.alloy"

# 4. Restart, BEFORE the Loki restart (clients retry for ~8.5 min)
ansible $H -i hosts.ini -b -m shell -a "systemctl restart alloy; sleep 10; systemctl is-active alloy"
```

Do not replay step 2-3: it overwrites `config.alloy.bak-tls` with the version already in `https`.

To **enrol** a new host with the `alloy_logging` role (`playbooks/site-logging.yml`), do step 1 (CA) first, then run the role. On a minimal Debian, install `gpg` beforehand (`ansible <host> -b -m apt -a "name=gpg state=present"`), otherwise `apt_repository` fails.

### A.3 K3s DaemonSet
Generate the `tls_config` block from the Ansible VM:

```bash
awk 'BEGIN{printf "          tls_config {\n            ca_pem = \""} NF{printf "%s\\n",$0} END{printf "\"\n          }\n"}' /lantern/tls/ca.crt
```

In `observability/alloy/values.yaml`, change the URL to `https://192.168.0.15:3100/…` and paste the block in the `endpoint` of `loki.write` (indentation of 6, 8, 10 and 12 spaces). Open a PR on `platform-gitops`, merge, then in ArgoCD: Refresh the `alloy` application, check the diff (only the ConfigMap changes), **Sync without Prune**. The chart's reload sidecar reloads the configuration without restarting the pods (allow 1 to 2 minutes). Do this **before** restarting Loki-02 (the pods retry meanwhile). Do not run `rollout restart` on the DaemonSet needlessly.

Check on a K3s node:

```bash
kubectl -n argocd get app alloy                                        # Synced
kubectl -n monitoring get cm alloy -o yaml | grep -nE 'url =|ca_pem' | cut -c1-110   # https and ca_pem
for p in $(kubectl -n monitoring get pods -l app.kubernetes.io/name=alloy -o name); do echo "$p $(kubectl -n monitoring logs $p -c alloy --since=1m | grep -c 'status=400')"; done   # 0 everywhere
```

### A.4 Verify
From the Ansible VM, with a metric query (POST method; `+` must be written `%2B`, otherwise it is read as a space):

```bash
# Loki-02: pods, by namespace
wget -qO- --ca-certificate=/lantern/tls/ca.crt --post-data='query=sum by (namespace) (count_over_time({namespace=~".%2B"}[3m]))' https://192.168.0.15:3100/loki/api/v1/query | python3 -c 'import sys,json; [print(r["metric"].get("namespace"), r["value"][1]) for r in json.load(sys.stdin)["data"]["result"]]'

# Loki-01, 02 or 03: hosts (replace <IP>)
wget -qO- --ca-certificate=/lantern/tls/ca.crt --post-data='query=sum by (host) (count_over_time({host=~".%2B"}[3m]))' https://<IP>:3100/loki/api/v1/query | python3 -c 'import sys,json; [print(r["metric"].get("host"), r["value"][1]) for r in json.load(sys.stdin)["data"]["result"]]'
```

All expected clients must appear with a non-zero value. A missing namespace may simply not have logged anything in 3 minutes: widen to `[30m]` before concluding. In Grafana, "Save & test" on the datasource. Avoid `/loki/api/v1/label/<name>/values?since=…` as proof: it can list old streams.

### A.5 Rollback
- **Loki**: `cp -a /etc/loki/config.yaml.bak-tls /etc/loki/config.yaml && systemctl restart loki`.
- **Clients**: if `config.alloy.bak-tls` is intact, restore it. Otherwise put the URL back to `http` with `sed -i 's#https://<IP>:3100#http://<IP>:3100#' /etc/alloy/config.alloy` then `systemctl restart alloy`.
- **DaemonSet**: revert the PR on `main`, then Sync again.
- **Grafana datasources**: put the URL back to `http` and remove the CA.
