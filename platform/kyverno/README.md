# Kyverno: image admission at deployment (US-15)

Kyverno is the policy engine chosen for the cluster. It checks every pod of the
application namespaces before it is created. Context: [ADR 6](../../_docs/adr/6.%20ImageAdmission.md).

| File | Role |
|---|---|
| `policies/verify-lantern-images.yaml` | Signature, provenance and allowed registry (starts in Audit) |

## What the policy checks

| Rule | Checks | Applies to |
|---|---|---|
| `verify-signature` | The image `10.4.111.200:18443/lantern/*` is signed with the CI key (digest verified, no Rekor) | Every pod of the cluster that uses such an image |
| `verify-provenance` | A signed SLSA provenance attestation (`https://slsa.dev/provenance/v0.2`) is attached | Same, except the `keycloak` namespace: `keycloak-theme` is signed but has no provenance yet |
| `allowed-registry` | Images come from `10.4.111.200:18443/lantern/`, except `postgres:17-alpine` and `mongo:7.0` | Namespaces `combat`, `dungeon`, `frontend-game`, `frontend-public`, `leaderboard`, `player`, `rewards`, `admission-test` |

Finding while writing the policy: the base `apps/_bases/dotnet-postgres` runs
`postgres:17-alpine` and the MongoDB manifests run `mongo:7.0`, both from a public
registry. They are listed in `allowed-registry` so the policy does not break
them. The clean fix is to mirror these images into Harbor and remove the
exception from the policy. Until then, the policy prohibition on public
registries (section 6) is not fully respected.

## What the cluster must provide before the policy works

Checklist for the installation of Kyverno. Items marked "to confirm" depend on
the installed version.

1. Kyverno 1.11 or later, admission controller with at least 2 replicas before `failurePolicy: Fail`.
2. **Registry access.** Kyverno reads signatures from Harbor, so it needs a pull
   credential. Use the robot account `kyverno-pull` (pull only, 90 days).
   Create the secret in the `kyverno` namespace and reference it in the Kyverno
   configuration (`imageRegistryCredentials`) (to confirm for the installed version).
3. **Harbor certificate.** Harbor has a self-signed certificate. Kyverno must
   trust the Harbor CA (mount the CA in the admission controller and set
   `SSL_CERT_DIR`, to confirm). Do not use `--allowInsecureRegistry` except as a
   documented temporary measure.
4. Network flow from the Kyverno pods to `10.4.111.200:18443` (Filtering policy).
5. For time-limited exceptions: `enablePolicyException: true` and a dedicated
   exception namespace (see `_docs/technical/image-admission-exceptions.md`).

## Rollout

1. Install Kyverno and apply the policy in **Audit** mode.
2. Run the 4 test cases (`_docs/technical/image-admission-cluster-tests.md`) and
   read the policy reports: every image deployed today must appear as passing.
   Check `kubectl get policyreport -A` and fix what fails.
3. Switch `validationFailureAction` to `Enforce` in a pull request.
4. Run the 4 test cases again and record the result in a verification report.
5. Only then set `failurePolicy: Fail`, after checking Kyverno is highly available.

## Rollback

Set `validationFailureAction: Audit` (or delete the policy) in a pull request.
In an emergency, `kubectl delete clusterpolicy verify-lantern-images` removes
the control at once. Argo CD will restore it, so also suspend the sync of the
application and log the action in a work item.
