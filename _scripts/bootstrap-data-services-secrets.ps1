[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$KubeConfig
)

# Crée les Secrets de MongoDB et RabbitMQ, et leurs copies dans les namespaces des applications.
# Ne crée que les Secrets manquants : un mot de passe existant n'est jamais régénéré.
# Quand un compte a deux Secrets (côté serveur et côté application), le mot de passe est lu
# dans le Secret serveur existant, pour que les deux restent identiques.
# Aucun mot de passe n'apparaît dans les arguments de commande, dans un fichier ou dans Git.

$ErrorActionPreference = 'Stop'

$producers = @('player', 'dungeon', 'combat', 'rewards')
$consumer = 'leaderboard'

function ConvertTo-Base64Utf8([string]$Value) {
    [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Value))
}

function ConvertFrom-Base64Utf8([string]$Value) {
    [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Value))
}

# 32 octets aléatoires en hexadécimal (64 caractères) : aucun caractère à échapper
# dans une URI MongoDB ni dans le JSON de l'API RabbitMQ.
# Compatible Windows PowerShell 5.1 et PowerShell 7.
function New-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ,$bytes
}

function New-RandomPassword {
    -join ((New-RandomBytes 32) | ForEach-Object { $_.ToString('x2') })
}

function Invoke-KubectlJson([hashtable]$Manifest) {
    $Manifest | ConvertTo-Json -Depth 20 -Compress |
        kubectl --kubeconfig $KubeConfig apply -f - | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'kubectl apply failed.' }
}

function Get-SecretData([string]$Namespace, [string]$Name) {
    $json = & kubectl --kubeconfig $KubeConfig -n $Namespace get secret $Name --ignore-not-found -o json
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect secret $Namespace/$Name." }
    if (-not $json) { return $null }
    $data = @{}
    # Windows PowerShell 5.1 reçoit la sortie de kubectl ligne par ligne.
    (($json -join "`n") | ConvertFrom-Json).data.PSObject.Properties | ForEach-Object {
        $data[$_.Name] = ConvertFrom-Base64Utf8 $_.Value
    }
    return $data
}

# Retourne le contenu du Secret ; le crée avec $Default s'il n'existe pas.
function Initialize-Secret([string]$Namespace, [string]$Name, [hashtable]$Default, [string]$Type = 'Opaque') {
    $existing = Get-SecretData $Namespace $Name
    if ($existing) {
        Write-Host "Secret $Namespace/$Name already exists, left unchanged."
        return $existing
    }
    $data = @{}
    foreach ($key in $Default.Keys) { $data[$key] = ConvertTo-Base64Utf8 $Default[$key] }
    Invoke-KubectlJson @{
        apiVersion = 'v1'
        kind = 'Secret'
        metadata = @{ name = $Name; namespace = $Namespace }
        type = $Type
        data = $data
    }
    return $Default
}

foreach ($namespace in @('mongodb', 'rabbitmq', 'redis')) {
    Invoke-KubectlJson @{ apiVersion = 'v1'; kind = 'Namespace'; metadata = @{ name = $namespace } }
}

# --- MongoDB ---------------------------------------------------------------
Initialize-Secret 'mongodb' 'mongodb-root' @{ username = 'root'; password = (New-RandomPassword) } 'kubernetes.io/basic-auth' | Out-Null

Initialize-Secret 'mongodb' 'mongodb-keyfile' @{ keyfile = [Convert]::ToBase64String((New-RandomBytes 756)) } | Out-Null

$mongoUsers = Initialize-Secret 'mongodb' 'mongodb-users' @{
    'leaderboard' = (New-RandomPassword)
    'leaderboard-migrator' = (New-RandomPassword)
}

$mongoHost = 'mongodb.mongodb.svc.cluster.local:27017'
$mongoOptions = 'authSource=progression_lake&replicaSet=rs0'
Initialize-Secret $consumer 'leaderboard-mongodb' @{
    'connection-string' = "mongodb://leaderboard:$($mongoUsers['leaderboard'])@$mongoHost/progression_lake?$mongoOptions"
    'migration-connection-string' = "mongodb://leaderboard-migrator:$($mongoUsers['leaderboard-migrator'])@$mongoHost/progression_lake?$mongoOptions"
} | Out-Null

# --- RabbitMQ --------------------------------------------------------------
Initialize-Secret 'rabbitmq' 'rabbitmq-admin' @{ username = 'admin'; password = (New-RandomPassword) } 'kubernetes.io/basic-auth' | Out-Null

$rabbitDefaults = @{}
foreach ($user in @($consumer) + $producers) { $rabbitDefaults[$user] = New-RandomPassword }
$rabbitUsers = Initialize-Secret 'rabbitmq' 'rabbitmq-users' $rabbitDefaults

foreach ($user in @($consumer) + $producers) {
    if (-not $rabbitUsers[$user]) {
        throw "rabbitmq/rabbitmq-users has no key '$user': add it by hand, then run this script again."
    }
    # Même nom de Secret dans chaque namespace applicatif, comme db-credentials.
    Initialize-Secret $user 'rabbitmq-credentials' @{ username = $user; password = $rabbitUsers[$user] } 'kubernetes.io/basic-auth' | Out-Null
}

# --- Redis -----------------------------------------------------------------
$redisPassword = New-RandomPassword
$redisAuth = Initialize-Secret 'redis' 'redis-auth' @{
    password = $redisPassword
    'users.acl' = "user default on >$redisPassword ~* &* +@all"
}
if (-not $redisAuth['password'] -or -not $redisAuth['users.acl']) {
    throw "redis/redis-auth must contain 'password' and 'users.acl': complete it by hand, then run this script again."
}
$redisConnectionString = "redis.redis.svc.cluster.local:6379,password=$($redisAuth['password']),abortConnect=false"
foreach ($service in @('dungeon', 'player', 'combat')) {
    $redisConnection = Initialize-Secret $service 'redis-connection' @{
        'connection-string' = $redisConnectionString
    }
    if ($redisConnection['connection-string'] -cne $redisConnectionString) {
        throw "$service/redis-connection does not match redis/redis-auth. Reconcile the Redis secrets before continuing."
    }
}

Write-Host 'MongoDB, RabbitMQ and Redis secrets are ready.'
