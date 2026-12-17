#Requires -Version 5.1

[CmdletBinding()]
param(
    [string]$GrafanaUrl,
    [string]$Namespace = 'default',
    [ValidateSet('development', 'deployments', 'health', 'service')]
    [string]$UpdateDashboard
)

$ErrorActionPreference = 'Stop'
$folderTitle = 'Lantern DevOps'
$folderUid = 'lantern-devops'
$dashboardDir = Join-Path $PSScriptRoot '../dashboards'

$dashboardNames = if ($UpdateDashboard) { $UpdateDashboard.ToLowerInvariant() } else {
    'development', 'deployments', 'health', 'service'
}
$dashboards = foreach ($name in $dashboardNames) {
    $path = Join-Path $dashboardDir "$name.json"
    Get-Content -LiteralPath $path -Raw -Encoding utf8 | ConvertFrom-Json
}

if (-not $GrafanaUrl) {
    $GrafanaUrl = Read-Host 'URL Grafana (ex. http://127.0.0.1:3000)'
}
[uri]$grafanaUri = $null
if (-not [uri]::TryCreate($GrafanaUrl, [UriKind]::Absolute, [ref]$grafanaUri) -or
    $grafanaUri.Scheme -notin 'http', 'https' -or
    -not $grafanaUri.Host -or $grafanaUri.Query -or $grafanaUri.Fragment -or $grafanaUri.UserInfo) {
    throw 'Saisis une URL Grafana valide, par exemple http://127.0.0.1:3000.'
}
$baseUrl = $grafanaUri.AbsoluteUri.TrimEnd('/')
$namespacePath = [uri]::EscapeDataString($Namespace)
$foldersApi = "/apis/folder.grafana.app/v1/namespaces/$namespacePath/folders"
$dashboardsApi = "/apis/dashboard.grafana.app/v1/namespaces/$namespacePath/dashboards"
$secureToken = Read-Host 'Jeton du compte de service Grafana' -AsSecureString
if ($secureToken.Length -eq 0) {
    throw 'Le jeton Grafana est vide.'
}
$headers = @{
    Authorization = 'Bearer ' + [System.Net.NetworkCredential]::new('', $secureToken).Password
    Accept = 'application/json'
}

function Invoke-GrafanaRequest {
    param(
        [string]$Path,
        [ValidateSet('GET', 'POST', 'PUT')]
        [string]$Method = 'GET',
        [hashtable]$Body,
        [switch]$AllowMissing
    )

    $request = @{
        Uri = "$baseUrl$Path"
        Method = $Method
        Headers = $headers
        TimeoutSec = 30
        MaximumRedirection = 0
        UseBasicParsing = $true
    }
    if ($Body) {
        $request.ContentType = 'application/json; charset=utf-8'
        $request.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 100 -Compress))
    }

    try {
        return (Invoke-RestMethod @request)
    } catch {
        $errorResponse = $_.Exception.Response
        if ($null -eq $errorResponse) {
            throw
        }
        $statusCode = [int]$errorResponse.StatusCode
        if ($AllowMissing -and $statusCode -eq 404) {
            return
        }
        throw "$Method $Path a renvoyé HTTP $statusCode. $($_.ErrorDetails.Message)"
    }
}

try {
    $folder = Invoke-GrafanaRequest -Path "$foldersApi/$folderUid" -AllowMissing
    if ($folder) {
        if ($folder.spec.title -cne $folderTitle) {
            throw "L'UID $folderUid est déjà utilisé par le dossier '$($folder.spec.title)'."
        }
    } else {
        $query = [uri]::EscapeDataString($folderTitle)
        $searchResults = Invoke-GrafanaRequest -Path "/api/search?type=dash-folder&query=$query"
        $matchingFolders = @($searchResults | Where-Object { $_.title -ceq $folderTitle })
        if ($matchingFolders.Count -gt 1) {
            throw "Plusieurs dossiers portent le nom '$folderTitle'."
        }
        if ($matchingFolders.Count -eq 1) {
            $folderUid = $matchingFolders[0].uid
        } else {
            if ($UpdateDashboard) {
                throw "Le dossier '$folderTitle' est introuvable."
            }
            Invoke-GrafanaRequest -Path $foldersApi -Method POST -Body @{
                metadata = @{ name = $folderUid }
                spec = @{ title = $folderTitle }
            } | Out-Null
            Write-Host "Dossier créé — $folderTitle"
        }
    }

    foreach ($dashboard in $dashboards) {
        $dashboardPath = "$dashboardsApi/$($dashboard.uid)"
        $existing = Invoke-GrafanaRequest -Path $dashboardPath -AllowMissing
        if ($existing) {
            if ($existing.metadata.annotations.'grafana.app/folder' -cne $folderUid) {
                throw "Le tableau '$($dashboard.title)' existe dans un autre dossier (UID $($dashboard.uid))."
            }
            if (-not $UpdateDashboard) {
                Write-Host "Déjà présent — $($dashboard.title)"
                continue
            }
            if (-not $existing.metadata.resourceVersion) {
                throw "La version du tableau '$($dashboard.title)' est introuvable."
            }
            Invoke-GrafanaRequest -Path $dashboardPath -Method PUT -Body @{
                metadata = @{
                    name = $dashboard.uid
                    resourceVersion = $existing.metadata.resourceVersion
                    annotations = $existing.metadata.annotations
                    labels = $existing.metadata.labels
                }
                spec = $dashboard
            } | Out-Null
            Write-Host "Mis à jour — $($dashboard.title)"
            continue
        }
        if ($UpdateDashboard) {
            throw "Le tableau '$($dashboard.title)' est introuvable (UID $($dashboard.uid))."
        }

        Invoke-GrafanaRequest -Path $dashboardsApi -Method POST -Body @{
            metadata = @{
                name = $dashboard.uid
                annotations = @{ 'grafana.app/folder' = $folderUid }
            }
            spec = $dashboard
        } | Out-Null
        Write-Host "Importé — $($dashboard.title)"
    }

    Write-Host "Dossier Grafana — $baseUrl/dashboards/f/$folderUid"
} finally {
    $headers.Clear()
    $secureToken.Dispose()
}
