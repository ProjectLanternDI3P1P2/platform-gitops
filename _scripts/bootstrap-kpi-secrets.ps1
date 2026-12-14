[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$KubeConfig,

    [Parameter(Mandatory = $true)]
    [string]$HarborCaPath
)

$ErrorActionPreference = 'Stop'
$namespace = 'monitoring'
$secretName = 'lantern-kpi-api'

function Get-KpiSecretName {
    $existing = & kubectl --kubeconfig $KubeConfig -n $namespace get secret $secretName --ignore-not-found -o name
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect Secret $namespace/$secretName."
    }
    return $existing
}

if (Get-KpiSecretName) {
    Write-Host "Secret $namespace/$secretName already exists."
    return
}

$inputs = [ordered]@{
    'github-token' = 'LANTERN_KPI_GITHUB_TOKEN'
    'sonar-token' = 'LANTERN_KPI_SONAR_TOKEN'
    'harbor-user' = 'LANTERN_KPI_HARBOR_USER'
    'harbor-token' = 'LANTERN_KPI_HARBOR_TOKEN'
}

function ConvertTo-Base64Utf8([string]$Value) {
    [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Value))
}

$data = @{}
foreach ($key in $inputs.Keys) {
    $variable = $inputs[$key]
    $value = [Environment]::GetEnvironmentVariable($variable)
    if ([string]::IsNullOrWhiteSpace($value)) {
        throw "Set $variable to a dedicated read-only credential."
    }
    $data[$key] = ConvertTo-Base64Utf8 ($value.Trim())
}

$harborCa = Get-Content -LiteralPath $HarborCaPath -Raw
if ($harborCa -notmatch '-----BEGIN CERTIFICATE-----' -or
    $harborCa -notmatch '-----END CERTIFICATE-----' -or
    $harborCa -match '-----BEGIN [^-]*PRIVATE KEY-----') {
    throw 'Supply the Harbor CA certificate chain in PEM format.'
}
$data['harbor-ca.crt'] = ConvertTo-Base64Utf8 $harborCa

$manifest = @{
    apiVersion = 'v1'
    kind = 'Secret'
    metadata = @{ name = $secretName; namespace = $namespace }
    type = 'Opaque'
    data = $data
}

# Use create so a concurrent bootstrap or an existing credential cannot be overwritten.
# Suppress native error output because an admission error can include the submitted object.
$manifest | ConvertTo-Json -Depth 6 -Compress |
    kubectl --kubeconfig $KubeConfig create -f - 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    $createExitCode = $LASTEXITCODE
    if (Get-KpiSecretName) {
        Write-Host "Secret $namespace/$secretName already exists."
        return
    }
    throw "Could not create Secret $namespace/$secretName (kubectl exit $createExitCode). Check the namespace and create permission."
}

Write-Host "Secret $namespace/$secretName created."
