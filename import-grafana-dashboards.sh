#!/usr/bin/env bash
set +x
set -euo pipefail

if [[ ${1:-} == "-h" || ${1:-} == "--help" ]]; then
    printf 'Usage: %s [URL_GRAFANA]\n' "${0##*/}"
    printf 'Namespace Grafana par défaut: default (variable GRAFANA_NAMESPACE).\n'
    exit 0
fi
if (( $# > 1 )); then
    printf 'Usage: %s [URL_GRAFANA]\n' "${0##*/}" >&2
    exit 2
fi
for command in curl jq; do
    if ! command -v "$command" >/dev/null; then
        printf 'Commande requise: %s\n' "$command" >&2
        exit 1
    fi
done

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
dashboard_dir="$script_dir/observability/devops-kpis/grafana/dashboards"
dashboard_names=(development deployments health service)
for name in "${dashboard_names[@]}"; do
    jq -e '(.uid | type == "string" and length > 0) and (.panels | type == "array")' \
        "$dashboard_dir/$name.json" >/dev/null
done

grafana_url=${1:-}
if [[ -z $grafana_url ]]; then
    read -r -p 'URL Grafana (ex. http://127.0.0.1:3000) : ' grafana_url
fi
if [[ ! $grafana_url =~ ^https?://[^/@?#[:space:]]+(/[^?#[:space:]]*)?$ ]]; then
    printf 'Saisis une URL Grafana valide, sans identifiants.\n' >&2
    exit 1
fi
grafana_url=${grafana_url%/}
read -r -s -p 'Jeton du compte de service Grafana : ' grafana_token
printf '\n'
if [[ -z $grafana_token ]]; then
    printf 'Le jeton Grafana est vide.\n' >&2
    exit 1
fi

folder_title='Lantern DevOps'
folder_uid='lantern-devops'
namespace=$(jq -rn --arg name "${GRAFANA_NAMESPACE:-default}" '$name | @uri')
folders_api="/apis/folder.grafana.app/v1/namespaces/$namespace/folders"
dashboards_api="/apis/dashboard.grafana.app/v1/namespaces/$namespace/dashboards"
response_file=$(mktemp)
trap 'rm -f -- "$response_file"' EXIT

grafana_request() {
    local method=$1 path=$2 body=${3:-} allow_missing=${4:-false} status message
    local -a options=()
    if [[ -n $body ]]; then
        options=(--header 'Content-Type: application/json' --data-binary @-)
    fi
    if ! status=$(printf '%s' "$body" | curl --disable --silent --show-error \
        --connect-timeout 10 --max-time 30 --request "$method" \
        --header @<(printf 'Authorization: Bearer %s\n' "$grafana_token") \
        --header 'Accept: application/json' "${options[@]}" \
        --output "$response_file" --write-out '%{http_code}' "$grafana_url$path"); then
        printf 'Impossible de joindre Grafana pour %s %s.\n' "$method" "$path" >&2
        return 1
    fi
    if [[ $status == 2?? ]]; then
        cat -- "$response_file"
        return
    fi
    if [[ $status == 404 && $allow_missing == true ]]; then
        return 0
    fi
    message=$(jq -r '.message // empty' "$response_file" 2>/dev/null || true)
    printf '%s %s a renvoyé HTTP %s. %s\n' "$method" "$path" "$status" "$message" >&2
    return 1
}

folder=$(grafana_request GET "$folders_api/$folder_uid" '' true)
if [[ -n $folder ]]; then
    if [[ $(jq -r '.spec.title' <<<"$folder") != "$folder_title" ]]; then
        printf "L'UID %s est déjà utilisé par un autre dossier.\n" "$folder_uid" >&2
        exit 1
    fi
else
    query=$(jq -rn --arg title "$folder_title" '$title | @uri')
    results=$(grafana_request GET "/api/search?type=dash-folder&query=$query")
    matching_folders=$(jq -c --arg title "$folder_title" '[.[] | select(.title == $title)]' <<<"$results")
    case $(jq 'length' <<<"$matching_folders") in
        0)
            body=$(jq -cn --arg uid "$folder_uid" --arg title "$folder_title" \
                '{metadata: {name: $uid}, spec: {title: $title}}')
            grafana_request POST "$folders_api" "$body" >/dev/null
            printf 'Dossier créé — %s\n' "$folder_title"
            ;;
        1) folder_uid=$(jq -er '.[0].uid' <<<"$matching_folders") ;;
        *)
            printf 'Plusieurs dossiers portent le nom %s.\n' "$folder_title" >&2
            exit 1
            ;;
    esac
fi

for name in "${dashboard_names[@]}"; do
    file="$dashboard_dir/$name.json"
    uid=$(jq -r '.uid | @uri' "$file")
    title=$(jq -r '.title' "$file")
    existing=$(grafana_request GET "$dashboards_api/$uid" '' true)
    if [[ -n $existing ]]; then
        existing_folder=$(jq -r '.metadata.annotations["grafana.app/folder"] // empty' <<<"$existing")
        if [[ $existing_folder != "$folder_uid" ]]; then
            printf 'Le tableau %s existe dans un autre dossier (UID %s).\n' "$title" "$uid" >&2
            exit 1
        fi
        printf 'Déjà présent — %s\n' "$title"
        continue
    fi

    body=$(jq -c --arg folder "$folder_uid" \
        '{metadata: {name: .uid, annotations: {"grafana.app/folder": $folder}}, spec: .}' "$file")
    grafana_request POST "$dashboards_api" "$body" >/dev/null
    printf 'Importé — %s\n' "$title"
done

printf 'Dossier Grafana — %s/dashboards/f/%s\n' "$grafana_url" "$folder_uid"
