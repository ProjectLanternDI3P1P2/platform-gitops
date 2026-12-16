# Test the image admission policies of the cluster

Date: 2026-12-16
Applies to: Kyverno v1.20 policies `verify-lantern-images` and `verify-lantern-provenance` (ImageValidatingPolicy), `restrict-lantern-image-registries` (ValidatingPolicy) ([platform/kyverno](../../platform/kyverno/README.md)), tasks T15.1 and T15.2.
Context: [ADR 6](../adr/6.%20ImageAdmission.md), [runbook](image-admission-runbook.md), [results of 2026-12-16](image-admission-verification-2026-12-16.md).

The tests create four real pods in the namespace `admission-test`. In Audit mode
the API server does not run the policies as a dry run, it only records the
result in a policy report once the pod exists, so `--dry-run=server` is not
used: it produces no report.

## 1. The four cases

| # | Manifest | Image | Expected in Deny mode |
|---|---|---|---|
| 1 | `admission-tests/01-signed.yaml` | `dungeon-backend` v2.9.1, signed by the CI key | Admitted |
| 2 | `admission-tests/02-unsigned.yaml` | An unsigned artifact of the `lantern` project | Refused by `verify-lantern-images`: no valid signature |
| 3 | `admission-tests/03-wrong-key.yaml` | An image signed with another key | Refused by `verify-lantern-images`: signature not matching the CI key |
| 4 | `admission-tests/04-foreign-registry.yaml` | `docker.io/library/nginx:1.27` | Refused by `restrict-lantern-image-registries`: registry not allowed |

The refusal message must state the image and the reason (acceptance criterion
of T15.1). Copy the real message into the verification report.

Pods are not expected to start: the namespace has no `harbor-pull` secret and the
only goal is the admission decision. `ImagePullBackOff` on cases 1 to 3 is normal.

## 2. Prerequisites

- A shell with `kubectl` on the cluster, with the right to create, get and delete pods
  in `admission-test`. In practice: `kube-master-01`, from a clone of `platform-gitops`.
- The namespace: `kubectl create namespace admission-test`.
- Policies in place and `READY true`: `kubectl get imagevalidatingpolicy,validatingpolicy`.
- The secret `kyverno-harbor-pull` (namespace `kyverno`) holds the token of the Harbor robot
  `robot$lantern+kyverno-pull`. If a policy reports `error` with `UNAUTHORIZED` on every
  image, the token in the secret is wrong: recreate the secret from the vault (it happened
  on 2026-12-16, see the report).
- Case 3: an image signed with a throwaway key (never the CI key), already pushed as
  `lantern/admission-test:wrong-key`; its digest is set in `03-wrong-key.yaml`. To recreate it:

```powershell
$img = "10.4.111.200:18443/lantern/admission-test"
mkdir $env:TEMP\wrongkey; cd $env:TEMP\wrongkey
cosign generate-key-pair                      # asks a password, creates cosign.key and cosign.pub
docker pull busybox:1.36
docker tag busybox:1.36 "${img}:wrong-key"
docker push "${img}:wrong-key"                # note the digest printed at the end
cosign sign --key cosign.key --tlog-upload=false --allow-insecure-registry "${img}@sha256:<digest>"
```

- Case 2: `02-unsigned.yaml` has the placeholder `DIGEST_UNSIGNED`. Use the digest of an
  unsigned artifact of the `lantern` project (for example the `frontend-game` digest
  noted in the report) before running.

## 3. Run

```bash
bash _docs/technical/admission-tests/run-audit-tests.sh audit    # policies in Audit
bash _docs/technical/admission-tests/run-audit-tests.sh deny     # policies in Deny
```

The script checks the cluster access and the rights, deletes the four pods of a
previous run, applies the four manifests, waits 60 seconds for the reports, prints
the policy reports, the Kyverno logs and the events, then a summary. In `audit` mode
it expects the four pods to be admitted; in `deny` mode it expects case 1 admitted and
cases 2 to 4 refused **by the expected policy and for the expected reason** (the script reads the
refusal message: a refusal by another webhook, or a case 3 refused because Harbor could not be read instead
of a signature mismatch, is reported as unexpected; case 2 accepts either, and the summary says which one
happened: an unsigned image refused by Harbor with HTTP 412 proves the pod is blocked, not that the
signature rule was evaluated). Exit code: 0 all as expected, 1 a mismatch, 2 the script could not
test (no access, missing right). The output is saved in `~/admission-results-<mode>-<date>.txt`.

The result per policy and per pod:

```bash
kubectl get policyreport -n admission-test -o yaml | grep -E "^\s+(name: t[1-4]-|policy:|result:)"
```

## 4. How to read the result

| Result in the report | Meaning |
|---|---|
| `pass` | The policy checked the pod and it complies, or the pod is not in its scope |
| `fail` | The pod violates the policy (in Deny mode the pod is refused) |
| `error` | The policy could not be evaluated (cannot read the image in the registry) |
| `skip` | The pod is covered by a `PolicyException` |

Expected in Audit mode (all pods admitted, `READY true` on the three policies):

| Case | `verify-lantern-images` | `verify-lantern-provenance` | `restrict-lantern-image-registries` |
|---|---|---|---|
| 1 `t1-signed` | pass | see section 5 | pass |
| 2 `t2-unsigned` | error or fail | error or fail | pass |
| 3 `t3-wrong-key` | fail | fail | pass |
| 4 `t4-foreign-registry` | pass (out of scope) | pass (out of scope) | fail |

Case 2: Harbor refuses to serve an unsigned artifact (HTTP 412, see the
[verification report of 2026-11-27](image-admission-verification-2026-11-27.md)), so
Kyverno cannot read it and reports `error`. The Kyverno rule alone is only testable
with Harbor Cosign enforcement disabled on a test project. Check in Deny mode that an
`error` does not let the pod through: the policies have `failurePolicy: Ignore`, which
admits a pod when the evaluation fails. If case 2 is admitted in Deny mode, the
policy must use `failurePolicy: Fail`.

## 5. Known limit: provenance

`verify-lantern-provenance` cannot pass today for any image: Harbor refuses to serve
the attestation artifact (`sha256-<digest>.att`) to a pull-only account. Details,
tests and options are in the [report of 2026-12-16](image-admission-verification-2026-12-16.md).
Until it is solved, keep this policy in Audit.

## 6. Record the result

Add a table (case, mode, result, copied message, date) to a verification report next
to the others, and link it from T15.2 in Azure DevOps.

## 7. Clean up

```bash
kubectl delete namespace admission-test
rm -rf ~/t ~/tests-noam                       # extracted copies of the tests, if any
```

```powershell
Remove-Item -Recurse -Force $env:TEMP\wrongkey      # deletes the throwaway key
```

In Harbor, delete the repository `lantern/admission-test`.
Rotate the secret of the `kyverno-pull` robot at the end of the tests and update both the
vault and the Kubernetes secret.
