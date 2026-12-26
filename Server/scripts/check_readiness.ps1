param(
    [string]$BaseUrl = "http://127.0.0.1:8081",
    [int]$TimeoutSeconds = 5
)

$ErrorActionPreference = "Stop"
$uri = "$($BaseUrl.TrimEnd('/'))/health/ready"
try {
    $response = Invoke-WebRequest -Uri $uri -UseBasicParsing -TimeoutSec $TimeoutSeconds
    if ($response.StatusCode -ne 200) {
        Write-Error "Readiness returned HTTP $($response.StatusCode)"
        exit 1
    }
    $body = $response.Content | ConvertFrom-Json
    if (-not $body.ready) {
        Write-Error "Readiness returned ready=false"
        exit 1
    }
    Write-Output "READY"
    exit 0
}
catch {
    # Do not print response bodies here: diagnostics can contain deployment
    # details and this command is intended for supervisor logs.
    Write-Error "Readiness probe failed"
    exit 1
}
