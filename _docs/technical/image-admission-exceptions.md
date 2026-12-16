# Image admission: time-limited exceptions and audit events

Date: 2026-12-16
Applies to: Kyverno v1.20 policies `verify-lantern-images`, `verify-lantern-provenance` (ImageValidatingPolicy) and `restrict-lantern-image-registries` (ValidatingPolicy), task T15.3.
Rules: [Image admission policy](../../security/Image%20admission%20policy.md), section 5 (7 days maximum, approval, logged).

## 1. Audit events: where to look

A refused or reported deployment leaves traces in three places.

| Where | What it shows | How to read it |
|---|---|---|
| Policy reports | One result per pod and policy (pass, fail, skip), with the message | `kubectl get policyreport -A` |
| Kyverno admission controller logs | Each evaluation with image, policy and message | Collected by Alloy (all pod logs) and sent to Loki. Filter: `{namespace="kyverno"} \|= "verify-lantern-images"` |
| Kubernetes events | Events on the pod or its controller | `kubectl get events -A` |

Decision: the audit trail of reference is the Kyverno logs in Loki, because the
monitoring stack already collects the logs of every namespace. Policy reports
give the current state, the logs give the history. To confirm after the
installation: a test rejection must be visible in Loki.

An exempted pod appears in the policy report with `result: skip` and the name
of the exception in the `exceptions` field.

## 2. Request an exception

Only the Security team approves. 7 days maximum.

1. Open a work item: image and digest, namespace, pod name, policy concerned,
   reason, risk accepted, duration, owner.
2. Security approves in the work item (comment with name and date).
3. Open a pull request that adds a `PolicyException` (template below) with the
   work item number and an expiry date. The file goes in `platform/kyverno/policies/`
   and must be listed under `resources:` in `platform/kyverno/policies/kustomization.yaml`:
   the Argo CD application `kyverno-policies` only renders what that kustomization
   references. Review follows the usual two approvals.
4. After the merge, synchronise the application: the application has no automated
   sync, so Argo CD does nothing by itself. In the Argo CD UI, open `kyverno-policies`
   and click Sync, or run `argocd app sync kyverno-policies`. Confirm in the cluster:
   `kubectl get policyexception -n kyverno` lists the exception. Log the
   deployment in the work item.
5. On the expiry date the exception is removed (section 3). Close the work item.

Template (namespace `kyverno`, one exception per pod, never a wildcard on all
namespaces):

```yaml
apiVersion: policies.kyverno.io/v1
kind: PolicyException
metadata:
  name: exc-<app>-<yyyymmdd>
  namespace: kyverno
  annotations:
    lantern.diiage/work-item: "<number>"
    lantern.diiage/approved-by: "<name of the Security approver>"
    lantern.diiage/expires: "<yyyy-mm-dd, 7 days maximum>"
spec:
  policyRefs:
    - name: verify-lantern-images       # only the policy that must be bypassed
      kind: ImageValidatingPolicy
  matchConditions:
    - name: only-this-pod
      expression: "object.metadata.namespace == '<namespace>' && object.metadata.name == '<pod name>'"
```

An exception on an `ImageValidatingPolicy` skips the whole policy for the matched
resource, not only one image. This is why the match must name the pod and the
namespace, and why the duration is short. A vulnerability in older Kyverno
releases ignored the `images` field of exceptions altogether (fixed upstream in
1.19.1, the cluster runs 1.20): do not rely on `images` or `allowedValues` to
narrow an exception, rely on `matchConditions`.

Prerequisite to confirm with the platform owner: `PolicyException` support must
be enabled in the Kyverno installation (Helm values `features.policyExceptions`,
enabled, with the namespace `kyverno`). It is not set in `platform/kyverno/values.yaml`
at the date of this document.

## 3. Expiry

Kyverno has no native expiry on a `PolicyException`. The application
`kyverno-policies` has no automated sync and no automated pruning (`syncPolicy` only
has sync options), so nothing is applied or removed until someone synchronises it.
Expiry is therefore done through the repository and a manual sync:

1. The annotation `lantern.diiage/expires` carries the date.
2. **Check, every Monday and on the expiry date**: list the exceptions that are
   past their date.

```bash
kubectl get policyexception -n kyverno -o json | python3 -c '
import sys, json, datetime
today = datetime.date.today().isoformat()
for e in json.load(sys.stdin)["items"]:
    exp = e["metadata"].get("annotations", {}).get("lantern.diiage/expires", "")
    if exp < today:
        print(e["metadata"]["name"], "expired" if exp else "no expiry date")'
```

3. An expired exception is removed by a pull request that deletes the file **and**
   its line in `platform/kyverno/policies/kustomization.yaml`. Deleting it from the
   repository is not enough: after the merge, synchronise with pruning enabled
   (Argo CD UI: Sync, tick Prune; or `argocd app sync kyverno-policies --prune`),
   because the application does not prune on its own.
4. Confirm the removal in the cluster, not in the repository:
   `kubectl get policyexception -n kyverno` must no longer list it, and the
   application `kyverno-policies` must be `Synced` (an exception still in the
   cluster but absent from Git shows as `OutOfSync`, pending prune). Close the work item.

## 4. Test the exception (T15.3)

Run after the four cases of [the cluster tests](image-admission-cluster-tests.md),
with the cases still in the report.

```bash
cd ~/platform-gitops    # clone of the repository, branch main
kubectl apply -f _docs/technical/admission-tests/exceptions/exc-test-t2-unsigned.yaml
kubectl delete pod t2-unsigned -n admission-test
sed 's/DIGEST_UNSIGNED/<digest of the unsigned artifact>/' _docs/technical/admission-tests/02-unsigned.yaml | kubectl apply -f -
sleep 60
kubectl get policyreport -n admission-test -o yaml | grep -B6 -A8 "t2-unsigned"
```

Expected: for `t2-unsigned`, `result: skip` with the exception name for the policy
`verify-lantern-images`, while the cases 3 and 4 still fail. Then delete the
exception and apply the pod again:

```bash
kubectl delete -f _docs/technical/admission-tests/exceptions/exc-test-t2-unsigned.yaml
kubectl delete pod t2-unsigned -n admission-test
sed 's/DIGEST_UNSIGNED/<digest of the unsigned artifact>/' _docs/technical/admission-tests/02-unsigned.yaml | kubectl apply -f -
# after 60 seconds the result is back to error or fail
```

The test exception is applied and deleted by hand with `kubectl`, it is not in `platform/kyverno/policies/` and Argo CD does not manage it. Record the results in the verification report.

## 5. What an exception never covers

- Disabling the policy or switching it to Audit to deploy something.
- A wildcard on namespaces or on all images.
- The signature and the provenance of the same image for more than 7 days.

For a vulnerability exception in Harbor (CVE allowlist with expiry date) see the
runbook, section 5.
