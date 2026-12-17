# Runbook: `lantern` realm security settings

Date: 2026-12-15
Applies to: Keycloak at `https://groupe7.diiage.org/auth`, realm `lantern`, client `lantern-public`.
Context and decisions: [ADR 7](../adr/7.%20KeycloakRealmSecurity.md). Demonstration script: [keycloak-demo.md](keycloak-demo.md).

The realm configuration is stored in the Keycloak database, not in Git. Never use `--import-realm` in production. Never paste the admin password, a token or a client secret in a chat, a ticket or a log.

## 1. What was changed on 2026-12-15 (task 290)

All settings are in the admin console (`https://groupe7.diiage.org/auth/admin/`), realm `lantern` selected in the top-left list.

| Setting | Value | Where in the console | Keycloak default |
|---|---|---|---|
| SSO Session Idle | 30 minutes | Realm settings > Sessions | 30 minutes |
| SSO Session Max | 10 hours | Realm settings > Sessions | 10 hours |
| Access Token Lifespan | 5 minutes | Realm settings > Tokens | 5 minutes |
| Revoke Refresh Token | On | Realm settings > Tokens | Off |
| Refresh Token Max Reuse | 0 | Realm settings > Tokens | 0 |
| Brute force detection | Lockout temporarily, 5 failures | Realm settings > Security defenses > Brute force detection | Disabled |
| Password policy | Minimum length 12, Not Contains Username, Not Email, Not Recently Used 3 | Authentication > Policies > Password policy | None |
| `lantern-public` Standard flow | On | Clients > lantern-public > Settings > Capability config | |
| `lantern-public` Direct access grants, Implicit flow | Off | same | |
| `lantern-public` PKCE Method | S256 | same (in older versions: Advanced > Advanced settings) | |
| `lantern-public` token and session lifespans | Inherits from realm settings | Clients > lantern-public > Advanced > Advanced settings | |

Not changed: realm `master`, client `argocd`, users and roles.

## 2. Check the configuration

Console: open each screen of the table above.

Command line (read only):

```bash
kubectl exec -it -n keycloak deploy/keycloak -- bash
KC=/opt/keycloak/bin/kcadm.sh
$KC config credentials --server http://localhost:8080/auth --realm master --user <admin>   # asks for the password
$KC get realms/lantern --fields accessTokenLifespan,ssoSessionIdleTimeout,ssoSessionMaxLifespan,revokeRefreshToken,refreshTokenMaxReuse,bruteForceProtected,failureFactor,passwordPolicy
$KC get clients -r lantern -q clientId=lantern-public --fields clientId,publicClient,standardFlowEnabled,implicitFlowEnabled,directAccessGrantsEnabled,attributes
```

Expected: `300`, `1800`, `36000`, `true`, `0`, `true`, `5`, a `passwordPolicy` containing `length(12)`, `notUsername`, `notEmail`, `passwordHistory(3)`; for the client `publicClient: true`, `standardFlowEnabled: true`, the two others `false`, and `"pkce.code.challenge.method": "S256"` in `attributes`.

Public check (no login): `https://groupe7.diiage.org/auth/realms/lantern/.well-known/openid-configuration` must answer with issuer `https://groupe7.diiage.org/auth/realms/lantern`.

## 3. Reapply the configuration (after a database restore or a drift)

```bash
$KC update realms/lantern \
  -s accessTokenLifespan=300 -s ssoSessionIdleTimeout=1800 -s ssoSessionMaxLifespan=36000 \
  -s revokeRefreshToken=true -s refreshTokenMaxReuse=0 \
  -s bruteForceProtected=true -s permanentLockout=false -s failureFactor=5 \
  -s 'passwordPolicy="length(12) and notUsername and notEmail and passwordHistory(3)"'
```

Then run the checks of section 2 and the validation of section 4.

## 4. Validation after any change

1. Sign in at `https://groupe7.diiage.org/game` with a test account: the Lantern theme is shown and the game loads.
2. Keep playing for more than 5 minutes: the player is not signed out (silent refresh works).
3. Open the game in two tabs for more than 5 minutes: no tab is signed out (refresh token rotation).
4. `https://groupe7.diiage.org/api/leaderboard/v1/public` answers without a token; `https://groupe7.diiage.org/api/leaderboard/v1/heroes` answers `401` without a token.
5. Five wrong passwords on a test account: the correct password is then refused for a while. Unlock the account afterwards (section 5).
6. Setting a password shorter than 12 characters on a test account is refused.

## 5. Common problems

| Symptom | Likely cause | What to do |
|---|---|---|
| A player says the correct password is refused | Account temporarily locked by brute force detection | Console: Users > the user > Details, switch off "Temporarily locked" (or wait). CLI: `$KC delete attack-detection/brute-force/users/<user-id> -r lantern` |
| Players are signed out every few minutes, often with several tabs open | Refresh token rotation and simultaneous refreshes | Check the frontend refresh logic first. Temporary fix: Realm settings > Tokens > Revoke Refresh Token = Off, then update ADR 7 |
| Players are signed out after 30 minutes without playing | Expected: SSO Session Idle | Nothing, unless the product owner asks for longer sessions (update ADR 7) |
| APIs answer `401` for signed-in players | Token issuer, `azp` or signing key not matching the Traefik middleware | Decode the token: `iss` must be `https://groupe7.diiage.org/auth/realms/lantern` and `azp` must be `lantern-public` (`apps/_components/keycloak-jwt/middleware.yaml`) |
| Login page shows "Invalid parameter: code_challenge_method" | Frontend does not send PKCE | Check the frontend Keycloak adapter configuration (`pkceMethod: 'S256'`) |
| Registration or password reset refused with a policy message | Password policy | Expected; the message tells the user which rule failed |

## 6. Rollback

Each setting can be set back to the "Keycloak default" column of section 1 in the console, then saved. No restart is needed; new values apply to new logins and refreshes. Record any rollback in ADR 7.
