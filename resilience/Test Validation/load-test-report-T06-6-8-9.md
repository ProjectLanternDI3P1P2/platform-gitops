# Load test report (T06.6, T06.8, T06.9)

Date: 16 December 2026, about 12:03 to 12:16 (Paris time)
Script: `resilience/load-test/lantern-load.js` (k6)

## 1. Test conditions

| Item | Value |
|---|---|
| Tool | k6 v2.4.0, run from a PC outside the cluster, through `https://groupe7.diiage.org` |
| Duration | 13 min 03 s |
| Load profile | steps of 10, 25, 50, 100 then 150 virtual players (30 s ramp-up and 2 min plateau per step) |
| Player journey | Keycloak login, hero classes, dungeon creation and read, dungeon map, combat hub negotiation, authenticated leaderboard, public leaderboard |
| Accounts | 20 test accounts (`loadtest001` to `loadtest020`), shared by the virtual players |
| Platform | 2 pods minimum and 4 maximum per API and per frontend (HPA, CPU 70%), Traefik from 3 to 6 pods |

What the test does not cover:

- Real-time combat goes through SignalR (WebSocket) and is not simulated: only the hub negotiation is tested.
- The frontends are not called, and `rewards` is not part of the journey.
- Login uses the "Direct access grants" mode (password), not the browser flow with PKCE.
- Dungeon creations go straight to the dungeon API, without going through Player.

## 2. Response times and errors (T06.8)

| Measure | Value |
|---|---|
| Iterations (complete journeys) | 11,205 |
| HTTP requests | 89,640 (114 per second on average) |
| Error rate | 0.00% (0 out of 89,640) |
| Checks | 100,845 passed out of 100,845 |

Response times, all routes combined:

| p50 | p90 | p95 | p99 | maximum |
|---|---|---|---|---|
| 45 ms | 98 ms | 141 ms | 300 ms | 3.11 s |

Response times per route:

| Route | p50 | p95 | p99 | maximum |
|---|---|---|---|---|
| Keycloak login | 96 ms | 372 ms | 858 ms | 3.11 s |
| Dungeon creation | 66 ms | 128 ms | 227 ms | 1.32 s |
| Authenticated leaderboard | 37 ms | 101 ms | 138 ms | 1.19 s |
| Public leaderboard | 35 ms | 96 ms | 134 ms | 1.11 s |

### Comparison with the targets

The targets below are the script's default thresholds. **They must be replaced by the targets validated by the team.**

| Target | Threshold | Result | Met |
|---|---|---|---|
| Error rate | below 1% | 0.00% | yes |
| Overall response time p95 | below 500 ms | 141 ms | yes |
| Overall response time p99 | below 1,500 ms | 300 ms | yes |
| Login p95 | below 800 ms | 372 ms | yes |
| Dungeon creation p95 | below 800 ms | 128 ms | yes |
| Authenticated leaderboard p95 | below 500 ms | 101 ms | yes |
| Public leaderboard p95 | below 300 ms | 96 ms | yes |

Login is the slowest route (p99 of 858 ms, maximum of 3.11 s). Keycloak reached 765m of CPU against a limit of 900m (see section 4).

## 3. Number of pods over time (T06.8)

Changes in the number of pods observed by the HPAs (sampled every 10 seconds):

| Time | Service | Pods |
|---|---|---|
| 12:02:39 | dungeon-api, leaderboard-api, Traefik | 2, 2 and 3 (starting point) |
| 12:03:52 | dungeon-api | 3 |
| 12:04:13 | dungeon-api | 4 (maximum) |
| 12:11:29 | leaderboard-api | 3 |
| 12:12:00 | leaderboard-api | 4 (maximum) |
| 12:14:04 | Traefik | 4 |
| 12:14:56 | Traefik | 5 (maximum: 6) |

Maximum reached per service: dungeon-api 4 out of 4, leaderboard-api 4 out of 4, Traefik 5 out of 6, and 2 (the minimum) for combat-api, player-api, rewards-api, frontend-game and frontend-public.

- `dungeon-api` reached its maximum within the first few minutes, during the first step. The CPU request of 100m makes the 70% threshold very low (70m), which triggers autoscaling very early.
- The scale-down after the test was observed at 12:26: `dungeon-api` and `leaderboard-api` were back to 2 pods and Traefik to 3 (their minimums). The exact time of the reductions was not recorded (monitoring was stopped right after the end of the test).

### Load received by Traefik

The Grafana graph below (query `sum(rate({namespace="kube-system", service="traefik"}[1m]))`) shows the five steps, with a peak of about 270 log lines per second.

![Traefik log lines per second during the test](grafana-traefik-test-charge.png)

## 4. CPU and memory (for T06.1)

Peaks observed on one container during the test (maximum across all pods, sampled every 30 seconds):

| Service | Maximum CPU | Maximum memory |
|---|---|---|
| dungeon-api | 436m | 223Mi |
| leaderboard-api | 240m | 175Mi |
| Keycloak | 765m | 579Mi |
| Traefik | 356m | 105Mi |
| player-api | 58m | 180Mi |
| combat-api | 40m | 164Mi |
| frontend-game | 22m | 70Mi |
| rewards-api | 10m | 134Mi |
| frontend-public | 3m | 63Mi |

The `combat`, `player`, `rewards` services and the frontends were only lightly loaded or not at all: their values are not representative. See `proposed-requests-limits-T06-1.md` for the proposed values.

## 5. PostgreSQL during the test (T06.9)

`max_connections` is 200. All the APIs and Keycloak use the same primary (`postgres-1`).

| Measure | Value |
|---|---|
| Total connections, maximum observed | 89 out of 200 (45%) |

Maximum observed per account:

| Account | Connections | Pods |
|---|---|---|
| keycloak | 25 | 2 |
| leaderboard | 24 | 4 (at maximum) |
| dungeon | 20 | 4 (at maximum) |
| player | 5 | 2 |
| combat | 2 | 2 |
| reward | 2 | 2 |
| postgres (administration) | 3 | |
| streaming_replica | 2 | |

The 89 connections in the total also include PostgreSQL's internal processes; the per-account maximums did not occur at the same time.

For `dungeon-api` and `leaderboard-api`, this is about 5 to 6 connections per pod, against a limit of 10 per pod.

**Estimate** (not measured): if all 5 APIs scaled to 4 pods with the same usage, we would reach about 5 × 4 × 6 = 120 connections, plus 25 for Keycloak, so about 150 out of 200.

### Did PostgreSQL limit the test?

**Nothing indicates that PostgreSQL limited this test**: 0% errors, stable response times and connections at 45% of the maximum.

This conclusion is partial. The four items requested by the task were not all measured:

| Item requested | Status |
|---|---|
| Active connections versus `max_connections` | measured (89 out of 200) |
| CPU and memory of the primary | not measured |
| Slow queries | not measured |
| Waiting locks | not measured |

### Actions

1. At the next test, also record `kubectl top pod -n database` every 30 seconds and `SELECT count(*) FROM pg_locks WHERE NOT granted;` every 10 seconds, and enable `log_min_duration_statement` to spot slow queries.
2. Set the Keycloak connection pool size (variable `KC_DB_POOL_MAX_SIZE`): it is not configured today.
3. Decide with the team whether to reduce `Maximum Pool Size` (10 today, 5 to 6 connections used per pod), or to put PgBouncer in front of the primary. See `_docs/technical/hpa-and-postgres-connections.md`.
4. Rerun the test with a more complete journey (combat over WebSocket, `rewards`, `player`) before drawing conclusions about the real margin.

## 6. Conclusion

The platform held 150 virtual players with no errors, with a p95 response time of 141 ms. Autoscaling reacted on the three most loaded services. The points to watch are Keycloak (close to its CPU limit) and the CPU requests that are too low on `dungeon-api` and `leaderboard-api`, which make them scale to the maximum number of pods very quickly.

## 7. Cleanup to do after the test

- Uncheck "Direct access grants" on the `lantern-public` client (realm `lantern`).
- Delete the accounts `loadtest001` to `loadtest020`.
- Check with the team whether the players and dungeons created in the `lantern` database should be erased.
