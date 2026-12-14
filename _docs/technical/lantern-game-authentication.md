# Project Lantern: production authentication

This document describes the production contract between Keycloak, Traefik and
the Project Lantern frontends. It applies to the public host
`https://groupe7.diiage.org`.

## What this deployment changes

- Keycloak serves the Lantern theme from the custom image
  `10.4.111.200:18443/lantern/keycloak-theme:v0.1.0`.
- Both frontends use the `lantern` realm and the `lantern-public` OIDC client at
  `https://groupe7.diiage.org/auth`.
- Traefik validates access tokens before it sends Player, Dungeon, Rewards, and
  authenticated Leaderboard requests to their services. It removes
  client-provided identity headers, then forwards
  `X-User-Id` from `sub`, `X-Username` from `preferred_username`, and `X-Roles`
  from Keycloak's `realm_access` claim. The role claim is forwarded as JSON;
  Leaderboard checks it for the warehouse operator role.
- The site at `/leaderboard` uses the exact anonymous route
  `/api/leaderboard/v1/public`. Traefik strips client-provided identity headers
  on this route as well.

## Realm safety

Do **not** add `--import-realm` to the production Keycloak command to deploy
this theme. The PostgreSQL database remains the source of truth for all
realms, including realms created manually by the operations team. The custom
image only adds files under `/opt/keycloak/themes/lantern`; it neither imports,
updates nor deletes realm data.

If an import is ever deliberately required, Keycloak skips an import whose
realm already exists; it is not a realm-update mechanism. Use the admin console
or an explicit, reviewed migration for changes to the existing `lantern`
realm. See the [Keycloak import and export documentation](https://www.keycloak.org/server/importExport).

## Operator prerequisites

1. Publish the Keycloak theme through the `CD - Publish Keycloak theme`
   workflow in `frontend-game`. A push to `dev` that changes `keycloak/**`
   publishes development tags. Creating a semantic release tag (`vX.Y.Z`)
   publishes the immutable image and requests the `Promote Keycloak theme
   image` GitOps workflow. The latter updates
   `platform/keycloak/deployment-keycloak.yaml` automatically.

   The workflow requires the existing `HARBOR_USERNAME`, `HARBOR_TOKEN`, and
   `GITOPS_DISPATCH_TOKEN` repository secrets. It builds on GitHub, then pushes
   from the `lantern-k3s-builders` runner so Harbor stays private.

2. Ensure the `keycloak` namespace contains the `harbor-pull` image-pull
   secret. The Keycloak Deployment now references it because the theme image is
   stored in Harbor.

3. Provide the existing TLS secret name for `groupe7.diiage.org`. Before the
   public rollout, update the Keycloak and frontend Ingresses to use the
   `websecure` entrypoint and that secret. The name is intentionally not guessed
   in this repository: setting a wrong one would break public login. Keycloak's
   hostname is already HTTPS and the frontend/token issuer assume HTTPS.

4. Verify the Traefik CRDs (`Middleware` from `traefik.io/v1alpha1`) are
   installed. The HelmChartConfig installs the `keycloak-jwt` experimental
   plugin on every Traefik replica; wait for the Traefik rollout before applying
   an Ingress that references it.

## Keycloak configuration

Keep existing manually managed realms unchanged. In the existing `lantern`
realm, configure (or verify) the client below:

| Setting | Value |
| --- | --- |
| Client ID | `lantern-public` |
| Client type | Public OpenID Connect client |
| Standard flow | Enabled |
| PKCE method | `S256` |
| Valid redirect URIs | `https://groupe7.diiage.org/*` |
| Valid post logout redirect URIs | `https://groupe7.diiage.org/*` or `+` to reuse valid redirect URIs |
| Web origins | `https://groupe7.diiage.org` |
| Login theme | `lantern` |

Enable user registration in the `lantern` realm if self-service account
creation must remain available. A valid access token must contain `sub`,
`preferred_username`, and `azp: lantern-public`; the latter is enforced by the
Traefik middleware.

Create the `operator` realm role and grant it only to accounts allowed to run
Leaderboard warehouse rebuilds. The local realm file defines the role but does
not assign it to the demo player. Production realm changes are made in Keycloak,
not through the theme deployment.

## Leaderboard rollout

Publish a `leaderboard-backend` release containing the hero ranking endpoints
and wait for its signed image promotion. The previously pinned development
image `dev-5392a2e59afa` predates those endpoints. Apply the public ingress and
verify that the anonymous endpoint answers before releasing
`frontend-public`. Once the public site has passed the following checks, the
game release can remove its leaderboard. Image promotion follows the
[application delivery process](application-delivery.md).

## Post-deploy validation

The public site's browser calls use same-origin `/api` paths. Nuxt SSR uses
`NUXT_API_GATEWAY_SERVER_URL=https://groupe7.diiage.org` to preserve the host
used by the Traefik Ingress and the public TLS identity. Before promoting a
new frontend image, verify DNS resolution, HTTPS connectivity and a successful
`GET /api/leaderboard/v1/public` from the frontend-public pod network. This also
checks whether the public address is reachable from inside the cluster.

1. Open `https://groupe7.diiage.org/auth/realms/lantern/.well-known/openid-configuration`.
   Its issuer must be `https://groupe7.diiage.org/auth/realms/lantern`.
2. Visit `/leaderboard` without signing in and check that it renders. A request
   to `/api/leaderboard/v1/public` must succeed without a token.
3. Call `/api/leaderboard/v1/heroes` or a Player or Dungeon API route without a
   token and verify that it returns `401`.
4. Sign in from the public leaderboard, check the Lantern Keycloak theme and
   confirm that the authenticated ranking and the player's statistics load.
   The services must receive the trusted `X-User-Id` header. Sign out and confirm
   that the site returns to the public ranking.
5. Confirm that `/auth` reaches Keycloak, `/` reaches `frontend-public`, and
   `/game` reaches `frontend-game` on the same host.
