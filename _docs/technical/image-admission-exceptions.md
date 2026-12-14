# Image admission: time-limited exceptions and audit events

Date: 2026-12-14
Applies to: Kyverno policy `verify-lantern-images`, task T15.3.
Rules: [Image admission policy](../../security/Image%20admission%20policy.md), section 5 (7 days maximum, approval, logged).

## 1. Audit events: where to look

A refused or reported deployment leaves traces in three places.

| Where | What it shows | How to read it |
|---|---|---|
| Policy reports | One result per pod and rule (pass, fail, message) | `kubectl get policyreport -A`, `kubectl get clusterpolicyreport` |
| Kyverno admission controller logs | Each rejection with image, rule and message | Collected by Alloy (all pod logs, label `namespace="kyverno"`) and sent to Loki. Filter: `{namespace="kyverno"} \|= "verify-lantern-images"` |
| Kubernetes events | `PolicyViolation` event on the pod or its controller | `kubectl get events -A --field-selector reason=PolicyViolation` |

Decision: the audit trail of reference is the Kyverno logs in Loki, because the
monitoring stack already collects the logs of every namespace (no change to
Alloy). Policy reports give the current state, the logs give the history. To
confirm after the installation: a test rejection must be visible in Loki.

## 2. Request an exception

Only the Security team approves. 7 days maximum.

1. Open a work item: image and digest, namespace, rule concerned, reason, risk
   accepted, duration, owner.
2. Security approves in the work item (comment with name and date).
3. Open a pull request that adds a `PolicyException` (template below) with the
   work item number and an expiry date. Review follows the usual two approvals.
4. After the merge, Argo CD applies it. Log the deployment in the work item.
5. On the expiry date the exception is removed (section 3). Close the work item.

Template (namespace `kyverno`, one exception per image, never a wildcard on all
namespaces):

```yaml
apiVersion: kyverno.io/v2
kind: PolicyException
metadata:
  name: exc-<app>-<yyyymmdd>
  namespace: kyverno
  annotations:
    lantern.diiage/work-item: "<number>"
    lantern.diiage/approved-by: "<name of the Security approver>"
    lantern.diiage/expires: "<yyyy-mm-dd, 7 days maximum>"
spec:
  exceptions:
    - policyName: verify-lantern-images
      ruleNames:
        - verify-signature        # only the rule that must be bypassed
  match:
    any:
      - resources:
          kinds: [Pod]
          namespaces: [<namespace>]
          names: ["<pod name prefix>*"]
```

Prerequisites (to confirm for the installed Kyverno version): policy exceptions
enabled (`enablePolicyException`) and the exception namespace set to `kyverno`;
support of exceptions for the image verification rules.

## 3. Expiry

Kyverno has no native expiry on a `PolicyException`. Two measures, the second
being mandatory:

1. **Automatic removal** (to validate on the installed version): a
   `ClusterCleanupPolicy` that deletes the `PolicyException` of the `kyverno`
   namespace whose annotation `lantern.diiage/expires` is in the past, run every
   hour. It must be tested before it is relied on.
2. **Check, every Monday and on the expiry date**: list the exceptions that are
   past their date.

```powershell
kubectl get policyexception -n kyverno -o json |
  ConvertFrom-Json | ForEach-Object { $_.items } |
  Where-Object { $_.metadata.annotations.'lantern.diiage/expires' -lt (Get-Date -Format yyyy-MM-dd) } |
  ForEach-Object { $_.metadata.name }
```

An expired exception is removed by a pull request that deletes the file (the
repository is the source of truth) and the work item is closed.

## 4. What an exception never covers

- Disabling the policy or switching it to Audit to deploy something.
- A wildcard on namespaces or on all images.
- The signature and the provenance of the same image for more than 7 days.

For a vulnerability exception in Harbor (CVE allowlist with expiry date) see the
runbook, section 5.
