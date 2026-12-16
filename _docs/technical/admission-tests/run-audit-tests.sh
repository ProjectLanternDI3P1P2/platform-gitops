#!/usr/bin/env bash
# Runs the four image admission cases (T15.2) and prints the Kyverno results.
# Only touches the namespace admission-test. Works in Audit and in Deny mode:
# in Deny mode a refused pod prints the webhook message when it is applied.
# Usage: bash run-audit-tests.sh   (from any folder; needs kubectl connected to the cluster)
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
NS=admission-test
UNSIGNED_DIGEST="${UNSIGNED_DIGEST:-sha256:a463c65a7176de03544dafd14e47ee076f248356691eef4ea310015f753830ab}"
OUT="$HOME/admission-results-$(date +%Y%m%d-%H%M).txt"
exec > >(tee "$OUT") 2>&1

echo "=== Policies"
kubectl get imagevalidatingpolicies,validatingpolicies

echo; echo "=== Namespace"
kubectl get namespace "$NS" >/dev/null 2>&1 || kubectl create namespace "$NS"

echo; echo "=== Case 1: signed image (expected: admitted, pass)"
kubectl apply -f "$DIR/01-signed.yaml"
echo; echo "=== Case 2: unsigned image (expected: fail)"
sed "s/DIGEST_UNSIGNED/${UNSIGNED_DIGEST}/" "$DIR/02-unsigned.yaml" | kubectl apply -f -
echo; echo "=== Case 3: image signed with another key (expected: fail)"
kubectl apply -f "$DIR/03-wrong-key.yaml"
echo; echo "=== Case 4: image from another registry (expected: fail)"
kubectl apply -f "$DIR/04-foreign-registry.yaml"

echo; echo "=== Pods"
kubectl get pods -n "$NS"

echo; echo "Waiting 60 s for the Kyverno reports..."
sleep 60

echo; echo "=== Policy reports (pod, policy, result, message)"
kubectl get policyreport -n "$NS" -o yaml | grep -E "^\s+(name: t[1-4]-|policy:|result:|message:)"

echo; echo "=== Kyverno admission controller logs about $NS (last 15 lines)"
kubectl logs -n kyverno -l app.kubernetes.io/component=admission-controller --tail=400 --prefix=false 2>/dev/null | grep -i "$NS" | tail -15

echo; echo "=== Events"
kubectl get events -n "$NS" --sort-by=.lastTimestamp | tail -15

echo; echo "Saved in $OUT"
