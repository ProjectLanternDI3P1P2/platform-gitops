# Proposed requests and limits (T06.1)

Date: 16 December 2026
To be reviewed by the team before applying in the manifests (T06.2).

## Method

- **At rest**: `kubectl top pods -A --containers` taken at 12:26, about ten minutes after the end of the test, once the pods were back to their minimum (highest value among the pods of a service).
- **Under load**: peak observed during the 13-minute load test (150 virtual players), sampled every 30 seconds. See `load-test-report-T06-6-8-9.md`.
- **Calculation rules**: CPU request close to the p95 observed under load, memory request close to the peak plus 20%, rounded, memory limit about 2 times the peak (a single measurement, hence some margin), CPU limit kept or raised if the peak comes close to it.

The values are **provisional**: they come from a single test, and the peaks are not p95 values.

## Table

| Service | Observed usage (at rest / peak under load) | Current requests | Current limits | Proposed requests | Proposed limits |
|---|---|---|---|---|---|
| dungeon-api | 6m, 211Mi / 436m, 223Mi | 100m, 256Mi | 1 CPU, 1Gi | 250m, 320Mi | 1 CPU, 512Mi |
| leaderboard-api | 4m, 143Mi / 240m, 175Mi | 100m, 256Mi | 1 CPU, 1Gi | 200m, 256Mi | 1 CPU, 512Mi |
| Keycloak | 3m, 582Mi / 765m, 579Mi | 250m, 1Gi | 900m, 1536Mi | 500m, 768Mi | 1500m, 1536Mi |
| Traefik | 3m, 96Mi / 356m, 105Mi | 200m, 256Mi | 1 CPU, 1Gi | 250m, 128Mi | 1 CPU, 256Mi |
| combat-api | 4m, 162Mi / 40m, 164Mi | 100m, 256Mi | 1 CPU, 1Gi | unchanged (lightly loaded) | unchanged |
| player-api | 3m, 174Mi / 58m, 180Mi | 100m, 256Mi | no CPU limit, 512Mi | unchanged (lightly loaded) | unchanged |
| rewards-api | 6m, 134Mi / 10m, 134Mi | 100m, 256Mi | 1 CPU, 1Gi | unchanged (not loaded) | unchanged |
| frontend-game | 1m, 70Mi / 22m, 70Mi | 50m, 128Mi | no CPU limit, 384Mi | unchanged (not loaded) | unchanged |
| frontend-public | 1m, 63Mi / 3m, 63Mi | 50m, 128Mi | no CPU limit, 384Mi | unchanged (not loaded) | unchanged |
| PostgreSQL (primary) | not measured | 250m, 512Mi | no CPU limit, 1Gi | to be measured | to be measured |

Memory changes very little between rest and load (the case for .NET applications and Keycloak, which hold on to their memory): the memory requests should therefore be close to the usage at rest, and not only to the peak.

## Status: values retained and applied (T06.2)

The team reviewed the table on 16/12/2026 and keeps all the proposed values. They were applied in platform-gitops (branch `t06-2-requests-limits`, PR no.: to be filled in).

- `dungeon-api` and `leaderboard-api`: new `resources.yaml` file in their overlay, so as not to modify combat and rewards, which share the `_bases/dotnet-api` base.
- Keycloak: `platform/keycloak/deployment-keycloak.yaml`.
- Traefik: `platform/traefik/k3s/helmchartconfig.yaml`.

Verification done after the merge, on 16/12/2026 around 13:25:

- Argo CD: `dungeon`, `leaderboard`, `keycloak`, `traefik` and `platform` are `Synced` and `Healthy`.
- `kubectl describe pod` confirms the requests and limits on dungeon, Keycloak and Traefik. No restarts, all pods are `Ready`.
- The HPAs show real metrics (for example `dungeon-api` 8%/70%), with no `<unknown>`.
- The combat, rewards, player and frontend pods keep their original values.

The behaviour of the HPAs with these new requests has not been retested under load.

## Points to decide with the team

1. **Keycloak**: its CPU reached 85% of its limit (765m out of 900m) and login is the slowest route. Raising the CPU limit to 1500m is proposed.
2. **CPU limit of `player-api` and the frontends**: they have none today, which avoids throttling. A decision is needed on whether to leave them as they are or to add one, and it should be noted here.
3. **Link with the HPAs**: the 70% threshold is computed on the CPU request. With 250m for `dungeon-api`, the scale-up threshold goes from 70m to 175m, which avoids scaling to the maximum number of pods in the first few minutes.
4. **Services lightly tested or not tested** (`combat`, `player`, `rewards`, frontends): to be measured with a more complete test journey before changing their values.
5. **PostgreSQL**: record `kubectl top pod -n database` during a next test.
