#!/usr/bin/env bash
set +x
set -euo pipefail

if [[ $# -eq 1 && ( $1 == -h || $1 == --help ) ]]; then
    printf 'Usage: %s <kubeconfig> <harbor-ca.pem>\n' "$0"
    exit 0
fi
if [[ $# -ne 2 || -z $1 || -z $2 ]]; then
    printf 'Usage: %s <kubeconfig> <harbor-ca.pem>\n' "$0" >&2
    exit 2
fi

kubeconfig=$1
harbor_ca=$2
namespace=monitoring
secret_name=lantern-kpi-api

run_kubectl() (
    unset LANTERN_KPI_GITHUB_TOKEN LANTERN_KPI_SONAR_TOKEN
    unset LANTERN_KPI_HARBOR_USER LANTERN_KPI_HARBOR_TOKEN
    exec kubectl --kubeconfig "$kubeconfig" "$@"
)

get_secret_name() {
    run_kubectl -n "$namespace" get secret "$secret_name" --ignore-not-found -o name
}

if ! existing=$(get_secret_name); then
    printf 'Could not inspect Secret %s/%s.\n' "$namespace" "$secret_name" >&2
    exit 1
fi
if [[ -n $existing ]]; then
    printf 'Secret %s/%s already exists.\n' "$namespace" "$secret_name"
    exit 0
fi

for name in LANTERN_KPI_GITHUB_TOKEN LANTERN_KPI_SONAR_TOKEN LANTERN_KPI_HARBOR_USER LANTERN_KPI_HARBOR_TOKEN; do
    if [[ ! ${!name-} =~ [^[:space:]] ]]; then
        printf 'Set %s to a dedicated read-only credential.\n' "$name" >&2
        exit 1
    fi
done

if [[ ! -f $harbor_ca || ! -r $harbor_ca ]] ||
    ! grep -q -- '-----BEGIN CERTIFICATE-----' "$harbor_ca" ||
    ! grep -q -- '-----END CERTIFICATE-----' "$harbor_ca" ||
    grep -q -- '-----BEGIN [^-]*PRIVATE KEY-----' "$harbor_ca"; then
    printf 'Supply the Harbor CA certificate chain in PEM format.\n' >&2
    exit 1
fi

encode() {
    base64 | tr -d '\n'
}

github_token=$(printf '%s' "$LANTERN_KPI_GITHUB_TOKEN" | encode)
sonar_token=$(printf '%s' "$LANTERN_KPI_SONAR_TOKEN" | encode)
harbor_user=$(printf '%s' "$LANTERN_KPI_HARBOR_USER" | encode)
harbor_token=$(printf '%s' "$LANTERN_KPI_HARBOR_TOKEN" | encode)
harbor_ca_data=$(encode < "$harbor_ca")

write_secret_json() {
    printf '{\n  "apiVersion": "v1", "kind": "Secret", "type": "Opaque",\n'
    printf '  "metadata": {"name": "%s", "namespace": "%s"},\n' "$secret_name" "$namespace"
    printf '  "data": {"github-token": "%s", "sonar-token": "%s",\n' "$github_token" "$sonar_token"
    printf '    "harbor-user": "%s", "harbor-token": "%s", "harbor-ca.crt": "%s"}\n}\n' \
        "$harbor_user" "$harbor_token" "$harbor_ca_data"
}

# Create only, with the payload on stdin. An admission error can include the submitted object.
if write_secret_json | run_kubectl create -f - >/dev/null 2>&1; then
    printf 'Secret %s/%s created.\n' "$namespace" "$secret_name"
elif existing=$(get_secret_name) && [[ -n $existing ]]; then
    printf 'Secret %s/%s already exists.\n' "$namespace" "$secret_name"
else
    printf 'Could not create Secret %s/%s. Check the namespace and create permission.\n' \
        "$namespace" "$secret_name" >&2
    exit 1
fi
