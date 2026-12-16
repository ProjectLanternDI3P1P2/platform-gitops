#!/usr/bin/env bash
# Runs the four image admission cases (T15.2) and checks the outcome of each one.
# Only touches the namespace admission-test.
#
# Usage: bash run-audit-tests.sh [audit|deny]     (default: audit)
#   audit: the four pods must be admitted; the failures are read in the policy reports.
#   deny : case 1 must be admitted; cases 2, 3 and 4 must be refused by the expected policy,
#          for the expected reason (a refusal by another webhook, or caused by a Harbor
#          read error where a signature failure is expected, is reported as unexpected).
# The four pods are deleted and created again at every run, so each run tests the
# admission again. Exit code: 0 when every case matches, 1 when a case does not,
# 2 when the cluster cannot be reached or the rights are missing.
set -u
MODE="${1:-audit}"
case "$MODE" in audit|deny) ;; *) echo "Usage: $0 [audit|deny]" >&2; exit 2 ;; esac
DIR="$(cd "$(dirname "$0")" && pwd)"
NS=admission-test
UNSIGNED_DIGEST="${UNSIGNED_DIGEST:-sha256:a463c65a7176de03544dafd14e47ee076f248356691eef4ea310015f753830ab}"
OUT="$HOME/admission-results-$MODE-$(date +%Y%m%d-%H%M).txt"
exec > >(tee "$OUT") 2>&1

echo "=== Mode: $MODE"
echo "=== Cluster access"
if ! kubectl get nodes >/dev/null 2>&1; then
  echo "ERROR: kubectl cannot reach the cluster. No case was tested." >&2; exit 2
fi
kubectl get namespace "$NS" >/dev/null 2>&1 || kubectl create namespace "$NS" || { echo "ERROR: cannot create $NS" >&2; exit 2; }
for verb in create delete get; do
  if [ "$(kubectl auth can-i "$verb" pods -n "$NS" 2>/dev/null)" != "yes" ]; then
    echo "ERROR: missing right to $verb pods in $NS. No case was tested." >&2; exit 2
  fi
done
echo "ok"

echo; echo "=== Policies"
kubectl get imagevalidatingpolicies,validatingpolicies || { echo "ERROR: cannot read the policies" >&2; exit 2; }

echo; echo "=== Clean the pods of a previous run"
kubectl delete pod t1-signed t2-unsigned t3-wrong-key t4-foreign-registry -n "$NS" --ignore-not-found --wait=true

FAILED=0
SUMMARY=""
# Reasons found in a refusal message
SIG_RE='signature verification failed|no matching signatures|no signatures found|invalid signature'
READ_RE='failed to get imagedata|UNAUTHORIZED|PROJECTPOLICYVIOLATION|HTTP 412|x509|connection refused|i/o timeout|failed to evaluate policy'
# run_case <number> <expected: admitted|refused> <manifest> <sed expr or -> <policy> <reason: signature|signature-or-harbor|registry>
run_case() {
  local n="$1" expected="$2" file="$3" sedexpr="$4" policy="$5" reason="$6" out rc got verdict why=""
  echo; echo "=== Case $n (expected: $expected)"
  if [ "$sedexpr" != "-" ]; then out="$(sed "$sedexpr" "$file" | kubectl apply -f - 2>&1)"; rc=$?
  else out="$(kubectl apply -f "$file" 2>&1)"; rc=$?; fi
  echo "$out"
  if [ "$rc" -eq 0 ]; then got=admitted
  elif echo "$out" | grep -qi "denied the request"; then
    got=refused
    # the refusal must come from the expected policy
    if ! echo "$out" | grep -q "$policy"; then got="refused-by-other-webhook"
    else
      case "$reason" in
        signature)
          echo "$out" | grep -Eqi "$SIG_RE" || got="refused-for-other-reason" ;;
        signature-or-harbor)
          if echo "$out" | grep -Eqi "$SIG_RE"; then why=" (reason: signature)"
          elif echo "$out" | grep -Eqi "$READ_RE"; then why=" (reason: Harbor read error, the signature rule was not evaluated)"
          else got="refused-for-other-reason"; fi ;;
        registry) : ;;
      esac
    fi
  else got="error"; fi
  if [ "$got" = "$expected" ]; then verdict="OK${why}"; else verdict="UNEXPECTED ($got)"; FAILED=1; fi
  SUMMARY="${SUMMARY}case $n: expected $expected by $policy, got $got -> $verdict"$'\n'
}

if [ "$MODE" = "audit" ]; then E2=admitted; else E2=refused; fi
run_case 1 admitted "$DIR/01-signed.yaml" - verify-lantern-images signature
run_case 2 "$E2" "$DIR/02-unsigned.yaml" "s/DIGEST_UNSIGNED/${UNSIGNED_DIGEST}/" verify-lantern-images signature-or-harbor
run_case 3 "$E2" "$DIR/03-wrong-key.yaml" - verify-lantern-images signature
run_case 4 "$E2" "$DIR/04-foreign-registry.yaml" - restrict-lantern-image-registries registry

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

echo; echo "=== Summary ($MODE)"
printf '%s' "$SUMMARY"
if [ "$FAILED" -eq 0 ]; then echo "RESULT: all admission outcomes match"; else echo "RESULT: at least one case does not match"; fi
echo "Saved in $OUT"
exit "$FAILED"
