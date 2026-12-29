# Verification report: image admission in the cluster (Audit mode)

Date: 2026-12-16
Scope: cluster side of the image admission chain (US-15, tasks T15.1, T15.2, T15.3), policies in **Audit** mode. Deny mode is not tested yet (planned after the platform owner enables it).
Context: [ADR 6](../adr/6.%20ImageAdmission.md), [runbook](image-admission-runbook.md), [test procedure](image-admission-cluster-tests.md), [registry-side report of 2026-11-27](image-admission-verification-2026-11-27.md)

## 1. Setup under test

| Item | Value |
|---|---|
| Cluster | k3s, three control-plane nodes, three workers |
| Kyverno | v1.20.0, three admission-controller replicas, installed by Helm through Argo CD |
| Policies | `verify-lantern-images` and `verify-lantern-provenance` (`ImageValidatingPolicy`), `restrict-lantern-image-registries` (`ValidatingPolicy`), all `READY true`, all in Audit, `failurePolicy: Ignore` |
| Trusted key | ECDSA P-256 public key of the CI signing key (same as the step "Verify signature" of `publish-and-promote.yaml`) |
| Registry access of Kyverno | secret `kyverno-harbor-pull` (namespace `kyverno`), Harbor robot `robot$lantern+kyverno-pull` (pull only) |
| Test namespace | `admission-test`, four pods created by `run-audit-tests.sh audit` |

## 2. Results

### 2.1 First run (09:36): the policies could not read any image

Policy `restrict-lantern-image-registries` worked (case 4 `fail`, cases 1 to 3 `pass`). Both
image policies returned `error` for cases 1, 2 and 3:

> failed to get imagedata: GET https://10.4.111.200:18443/v2/lantern/\<repository\>/manifests/sha256:...: UNAUTHORIZED: unauthorized to access repository ..., action: pull

Cause: the token stored in the secret `kyverno-harbor-pull` was rejected by Harbor. The token
service returned a token with an empty list of actions (`actions: []`) and the manifest request
answered HTTP 401. The token kept in the vault for the same robot returned HTTP 200. There was
no certificate or network problem. The secret was recreated from the vault entry, with the
token typed by the operator and never written to a file.

Lesson: the script checks admission only (all pods admitted) and reported "all admission outcomes
match" although both image policies were in `error`. In Audit mode the policy reports must always
be read next to the script summary.

### 2.2 Second run (10:05), after the secret was replaced

| Case | Image | `restrict-lantern-image-registries` | `verify-lantern-images` | `verify-lantern-provenance` |
|---|---|---|---|---|
| 1 `t1-signed` | `dungeon-backend` v2.5.0 (`sha256:433662fa...`) | pass | **pass** | fail (see section 3) |
| 2 `t2-unsigned` | `frontend-game` (`sha256:a463c65a...`), unsigned | pass | error | error |
| 3 `t3-wrong-key` | `admission-test:wrong-key` (`sha256:b7f3d86d...`), signed with a throwaway key | pass | **fail** | **fail** |
| 4 `t4-foreign-registry` | `docker.io/library/nginx:1.27` | **fail** | pass (out of scope) | pass (out of scope) |

Messages copied from the policy reports and the Kyverno logs (the report messages are cut at the
end in the capture):

- Case 3, signature: `Lantern image signature verification failed. Images must be signed with ...`; log: `failed to verify cosign signatures: no matching signatures: invalid signature when validating ASN.1 encoded signature`.
- Case 3, provenance: `Lantern image provenance verification failed. A signed SLSA v0.2 provenance attestation is required.; ... failed to verify cosign signatures: no matching attestations`.
- Case 4: `Image refused by the Lantern image admission policy: application pods ...`.
- Case 2: `failed to evaluate policy: failed to get imagedata: GET https://10.4.111.200:18443/v2/lantern/frontend-game/manifests/sha256:a463c65a...:` (the end of the message, the registry error, was not captured; Harbor answers HTTP 412 for an unsigned artifact, see the report of 2026-11-27).

Admission outcome in Audit mode: the four pods were admitted, as expected.

What this proves: a signed Lantern image is recognised by the signature policy, an image signed with
another key is detected, an image from another registry is detected. What it does not prove yet:
the refusal itself (Deny mode), and the provenance check (section 3).

Observations on the pods, not related to admission: the image pulls of cases 1 to 3 fail
(`ImagePullBackOff`), because the namespace has no `harbor-pull` secret, and one node reported
`x509: certificate signed by unknown authority` for the Harbor certificate (the Harbor CA is not
trusted by containerd on that node). Real workloads pull from other namespaces, so this has to
be checked by the platform owner on every node.

## 3. Finding: the provenance cannot be verified because of Harbor

`verify-lantern-provenance` failed for the signed image of case 1:

> failed to verify cosign signatures: GET https://10.4.111.200:18443/v2/lantern/dungeon-backend/manifests/sha256-433662fa....att: PROJECTPOLICYVIOLATION: The image is not signed by cosign.

The attestation is stored by `cosign attest` as a separate artifact tagged `sha256-<image digest>.att`.
Harbor applies its two project rules to it as it does to an image.

Tests (HTTP manifest requests with the Kyverno robot, 2026-12-16):

| Test | Result |
|---|---|
| `.sig` of `dungeon-backend` (v2.5.0 and v2.9.0) | HTTP 200 |
| `.att` of `dungeon-backend` v2.5.0 and v2.9.0 | HTTP 412 |
| Last three `.att` of each of the seven services (`dungeon-backend`, `player-backend`, `combat-backend`, `reward-backend`, `leaderboard-backend`, `frontend-game`, `frontend-public`), 21 in total | HTTP 412 for all |

So the problem is general, not specific to one service. In the Harbor artifact list, each image has the
signature accessory, and each `.att` artifact has no accessory (unsigned) and a vulnerability scan in
error.

### Correction applied, first rule

The `.att` artifact was not signed. Pull request 169 of platform-gitops adds a step to
`publish-and-promote.yaml` that signs it with the CI key (digest read from the Harbor API, then
`cosign sign`). `dungeon-backend` took it through pull requests 114, 115 and 116 (the
services pin the shared workflow by commit) and release v2.9.1 was built (CD run 41, digest
`sha256:2343f3fff6ccfa64c49f3d797197f953bdf47fcd7144f4875d7164872643146d`).
In Harbor the `.att` of v2.9.1 now carries a `signature.cosign` accessory, the previous ones have none.

### Remaining blocker, second rule

The Kyverno robot still gets HTTP 412 on the signed `.att`, with a new message:

> current image with "Error" status of vulnerability scanning cannot be pulled due to configured policy in 'Prevent images with vulnerability severity of "Critical" or higher from running.'

The scan status of every `.att` artifact in Harbor is `Error` (the scanner is built for images, an attestation
is not one, so the cause is probably that), and the rule "Prevent vulnerable images" refuses every artifact in that state. The CD
robots (pull, push and read artifact) read the same `.att` without error during the pipeline,
while `kyverno-pull` (pull only) cannot. This difference was not explained.

### Options (decision to take with the platform owner)

1. Keep `verify-lantern-provenance` in Audit and record the provenance as an open point. No change in Harbor.
2. Store signatures and attestations in a second Harbor project without the two rules (cosign supports it with `COSIGN_REPOSITORY`), with a read-only robot, and point the policy to it. It touches Harbor, the shared workflow and the policy.
3. Find out why the CD robots are not blocked, and give the Kyverno robot the same effective rights only if that does not weaken the pull-only principle. Not recommended before the cause is known.

The images already published keep an unsigned `.att` until they are rebuilt. After the pin of the shared workflow is
updated in each service (only `dungeon-backend` is done), a new release signs it.

## 4. Other points for the platform owner

- **Failure policy.** The policies use `failurePolicy: Ignore`. Case 2 (unsigned image) ends in `error`, because Harbor refuses to serve it. In Deny mode an evaluation error may let the pod through. Test it (cases 2 and 3 in Deny) and use `failurePolicy: Fail` if case 2 is admitted.
- **PolicyException.** `features.policyExceptions` is not enabled in `platform/kyverno/values.yaml`, so the exception procedure ([exceptions](image-admission-exceptions.md)) cannot be tested before it is.
- **Keycloak image without digest (blocks Deny).** `platform/keycloak/deployment-keycloak.yaml` runs `lantern/keycloak-theme:v0.9.0` by tag only, while `verify-lantern-images` requires a digest (`verifyDigest: true`) and also applies to the `keycloak` namespace. In Deny the Keycloak pod would be refused at its next restart or rollout. Before the switch: get the digest of `v0.9.0` in Harbor (and check it is signed), pin it in the deployment (`keycloak-theme:v0.9.0@sha256:...`), and check the manifests of all workloads that use an image of the `lantern` project: all the application overlays already pin a digest, Keycloak is the only one found without.
- **Services not yet on the signing workflow.** Services that pin an older commit of the shared workflow, and `keycloak-theme` (separate workflow in `frontend-game`, signature without provenance, promoted by tag only), will be refused by the policies once in Deny.

## 5. Criteria status

| Criterion | Status |
|---|---|
| The policy verifies the signature with the trusted key (T15.1) | Covered in Audit: signed image `pass`, wrong key `fail` |
| An unsigned image is detected (T15.1) | Covered in Deny: refused (Harbor read error, section 7) |
| An image from another registry is detected (T15.1) | Covered in Audit: `fail` |
| The provenance is verified (T15.1) | **Not covered**, blocked by Harbor (section 3) |
| A rejection message states the image and the reason (T15.1) | Covered in Deny: real messages in section 7 |
| Compliant and non-compliant deployment tests (T15.2) | Run in Audit and in Deny (section 7) |
| Exceptions with expiry and audit events (T15.3) | Exception test done (section 7); Loki trace pending |

## 6. Next steps

0. Before Deny: pin the Keycloak image by digest (section 4) and check that no other workload uses a tag without a digest.
1. Platform owner: enable Deny on `verify-lantern-images` and `restrict-lantern-image-registries` only, after a clean Audit run with the v2.9.1 image as case 1; keep the provenance policy in Audit; check `failurePolicy`.
2. Run `run-audit-tests.sh deny` (it checks the policy and the reason of each refusal), copy the real refusal messages into this report.
3. Enable `features.policyExceptions`, run the exception test ([exceptions](image-admission-exceptions.md), section 4).
4. Check a test rejection in Loki (`{namespace="kyverno"} |= "verify-lantern-images"`).
5. Decide the provenance option (section 3) and update the pin of the shared workflow in the other services.
6. Clean up: namespace `admission-test`, repository `lantern/admission-test`, throwaway key, rotate the `kyverno-pull` robot secret.

## 7. Deny run and exception test (2026-12-17)

State at the run (reported by the platform owner): `verify-lantern-images` and `restrict-lantern-image-registries` in Deny with `failurePolicy: Fail`, `verify-lantern-provenance` still in Audit (section 3), three admission controller replicas, Harbor CA deployed on the nodes, `PolicyException` enabled in the namespace `kyverno-exceptions`. Script: `run-audit-tests.sh deny` (version of `main`), run at 16:45 on kube-master-01. Result: `RESULT: all admission outcomes match`.

| Case | Expected | Result | Decided by |
|---|---|---|---|
| 1. signed image (dungeon-backend v2.9.1 by digest) | admitted | admitted | `verify-lantern-images` |
| 2. unsigned image (frontend-game `sha256:a463c65a...`) | refused | refused | `verify-lantern-images` |
| 3. image signed with another key | refused | refused | `verify-lantern-images` |
| 4. image from another registry | refused | refused | `restrict-lantern-image-registries` |

Real refusal messages (shortened):

- Case 2: `admission webhook "ivpol.validate.kyverno.svc-fail-finegrained-verify-lantern-images" denied the request: Policy verify-lantern-images error: failed to evaluate policy: failed to get imagedata: GET https://10.4.111.200:18443/v2/lantern/frontend-game/manifests/sha256:a463c65a...: PROJECTPOLICYVIOLATION: The image is not signed by cosign.` The refusal comes from Harbor refusing to serve the unsigned image to Kyverno: the signature rule itself is not evaluated, and with `failurePolicy: Fail` the evaluation error blocks the pod.
- Case 3: `Policy verify-lantern-images failed: Lantern image signature verification failed. Images must be signed with the trusted CI Cosign key.; verification details: image "10.4.111.200:18443/lantern/admission-test@sha256:b7f3d86d..." attestor "lanternCI": failed to verify cosign signatures: no matching signatures: invalid signature when validating ASN.1 encoded signature`
- Case 4: `Policy restrict-lantern-image-registries failed: Image refused by the Lantern image admission policy: application pods must use images from 10.4.111.200:18443/lantern/. Approved database exceptions: postgres:17-alpine and mongo:7.0. See _docs/technical/image-admission-runbook.md.`

Case 1 pod: the policy report still shows `verify-lantern-provenance` as `fail` (Audit, expected, section 3). The pod then restarts in `BackOff` because the test namespace has no application configuration, which is unrelated to admission.

### Exception test (T15.3)

1. The exception `exc-test-t2-unsigned-20261216` was first created in the namespace `kyverno`: `kubectl apply` printed `PolicyException resource namespace must match the defined namespace` and case 2 was still refused. Kyverno only takes exceptions from `kyverno-exceptions`. The manifest and the procedure were corrected.
2. With the exception in `kyverno-exceptions` (15 s wait): case 2 was **admitted** (`pod/t2-unsigned created`).
3. After deleting the exception and the pod, the list was empty and case 2 was **refused again** with the same message as above.

So an exception is effective, limited to the named pod, and its removal restores the refusal. The expiry is still carried by the annotation and the weekly check (exceptions doc, section 3). Not done: the Loki trace of a refusal.

### Remaining

- Loki trace of a refusal (`{namespace="kyverno"} |= "verify-lantern-images"`).
- Provenance decision (section 3) and bump of the shared workflow pin in the other services.
- Clean up: namespace `admission-test`, repository `lantern/admission-test`, throwaway key, rotate the `kyverno-pull` robot secret.
