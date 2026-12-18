[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$KubeConfig
)

$ErrorActionPreference = 'Stop'
$namespace = 'player'
$secretName = 'keycloak-account-deletion'

function Test-PlayerKeycloakSecret {
    # Ask kubectl to print only the key status, never the existing credential.
    $format = 'go-template={{if and .data (index .data `client-secret`)}}ready{{else}}invalid{{end}}'
    $status = & kubectl --kubeconfig $KubeConfig -n $namespace get secret $secretName --ignore-not-found -o $format
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect Secret $namespace/$secretName."
    }
    if (-not $status) { return $false }
    if ($status -ne 'ready') {
        throw "Secret $namespace/$secretName must contain a non-empty 'client-secret' key. Left unchanged."
    }
    return $true
}

if (Test-PlayerKeycloakSecret) {
    Write-Host "Secret $namespace/$secretName already exists, left unchanged."
    return
}

$clientSecret = $env:KEYCLOAK_ACCOUNT_DELETION_SECRET
if ($null -eq $clientSecret) {
    if ([Console]::IsInputRedirected) {
        throw 'Set KEYCLOAK_ACCOUNT_DELETION_SECRET when running without an interactive terminal.'
    }
    $secureSecret = Read-Host 'Keycloak client secret for lantern-account-deletion' -AsSecureString
    $clientSecret = [System.Net.NetworkCredential]::new('', $secureSecret).Password
}
if ([string]::IsNullOrWhiteSpace($clientSecret)) {
    throw 'The Keycloak client secret cannot be empty.'
}

$manifest = @{
    apiVersion = 'v1'
    kind = 'Secret'
    metadata = @{ name = $secretName; namespace = $namespace }
    type = 'Opaque'
    data = @{ 'client-secret' = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($clientSecret)) }
}

# Create only. An admission error can contain the submitted Secret.
$manifest | ConvertTo-Json -Depth 6 -Compress |
    kubectl --kubeconfig $KubeConfig create -f - 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    $createExitCode = $LASTEXITCODE
    if (-not (Test-PlayerKeycloakSecret)) {
        throw "Could not create Secret $namespace/$secretName (kubectl exit $createExitCode). Check the namespace and create permission."
    }
    Write-Host "Secret $namespace/$secretName was created concurrently, left unchanged."
    return
}

Write-Host "Secret $namespace/$secretName created."
