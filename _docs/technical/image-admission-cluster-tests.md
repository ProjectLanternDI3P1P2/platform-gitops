# Test the image admission policy of the cluster

Date: 2026-12-14
Applies to: Kyverno policy `verify-lantern-images` ([platform/kyverno](../../platform/kyverno/README.md)), task T15.2.
Context: [ADR 6](../adr/6.%20ImageAdmission.md), [runbook](image-admission-runbook.md).

The tests send pods to the API server with `--dry-run=server`: the admission
webhooks run, nothing is created. Run them in Audit mode (the result is a
report) and again in Enforce mode (the pod is refused).

## 1. The four cases

| # | Manifest | Image | Expected in Enforce mode |
|---|---|---|---|
| 1 | `admission-tests/01-signed.yaml` | `dungeon-backend` v2.5.0, signed by the CI key | Admitted |
| 2 | `admission-tests/02-unsigned.yaml` | An unsigned artifact of the `lantern` project | Rejected: no valid signature |
| 3 | `admission-tests/03-wrong-key.yaml` | An image signed with another key | Rejected: signature not matching the CI key |
| 4 | `admission-tests/04-foreign-registry.yaml` | `docker.io/library/nginx:1.27` | Rejected: registry not allowed |

The rejection message must state the image and the reason (acceptance criterion
of T15.1). Copy the real message into the verification report.

Note on case 2: Harbor itself refuses to serve an unsigned image (HTTP 412, see
the [verification report of 2026-11-27](image-admission-verification-2026-11-27.md)).
Kyverno then cannot read the image and the pod is rejected as well. This proves
the rejection, but the message comes from the registry error. To test the Kyverno
rule alone, run case 2 with Harbor Cosign enforcement disabled on a test project.

## 2. Prepare

```powershell
kubectl create namespace admission-test
```

For case 3, create an image signed with a throwaway key (never use the CI key):

```powershell
$img = "10.4.111.200:18443/lantern/admission-test"
mkdir $env:TEMP\wrongkey; cd $env:TEMP\wrongkey
cosign generate-key-pair                      # asks a password, creates cosign.key and cosign.pub
docker pull busybox:1.36
docker tag busybox:1.36 "${img}:wrong-key"
docker push "${img}:wrong-key"                # note the digest printed at the end
cosign sign --key cosign.key --tlog-upload=false --allow-insecure-registry "${img}@sha256:<digest>"
```

The digest of the `wrong-key` image is already set in `03-wrong-key.yaml`. For case 2, put the
digest of an unsigned artifact in `02-unsigned.yaml` (`DIGEST_UNSIGNED`).
If the Harbor scan of `busybox` reports a CRITICAL finding, pulls are blocked:
pick another small image.

## 3. Run

```powershell
foreach ($f in Get-ChildItem _docs\technical\admission-tests\*.yaml) {
  "=== $($f.Name)"
  kubectl apply --dry-run=server -f $f.FullName
}
```

Audit mode: the four pods are admitted, but the policy report lists the failures:

```powershell
kubectl get policyreport -n admission-test
kubectl get policyreport -n admission-test -o yaml | Select-String -Pattern "result: fail" -Context 0,6
```

Enforce mode: cases 2, 3 and 4 return an error from the webhook, case 1 returns
`pod/t1-signed created (server dry run)`.

## 4. Record the result

| Case | Mode | Result | Message (copied) | Date |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |

Add the table to a verification report next to the one of 2026-11-27 and link
it from T15.2 in Azure DevOps.

## 5. Clean up

```powershell
kubectl delete namespace admission-test
Remove-Item -Recurse -Force $env:TEMP\wrongkey      # deletes the throwaway key
```

In Harbor, delete the repository `lantern/admission-test`.
