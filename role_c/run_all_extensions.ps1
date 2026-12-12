
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$required = @(
    "runner_commercial.py", 
    "capture.py",
    "analyze.py",
    "tls_lab\combined_ca.pem",
    "tls_lab\proxy\mitmproxy-ca-cert.cer",
    "commercial_extensions\inventory.csv"
)

foreach ($file in $required) {
    if (-not (Test-Path $file)) {
        throw "Missing required file: $file"
    }
}

$inventory = Import-Csv commercial_extensions\inventory.csv
$order = @(
    "retailmenot",
    "honey",
    "rakuten",
    "capitaloneshopping",
    "keepa",
    "studentbeans",
    "camelizer"
)

$certPath = (Resolve-Path "tls_lab\proxy\mitmproxy-ca-cert.cer").Path
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($certPath)
$thumbprint = $cert.Thumbprint
$alreadyTrusted = Test-Path "Cert:\CurrentUser\Root\$thumbprint"

$batchId = Get-Date -Format "yyyyMMdd_HHmmss"
$batchDir = "results\batches\$batchId"
New-Item -ItemType Directory -Force $batchDir | Out-Null

$results = @()

try {
    if (-not $alreadyTrusted) {
        Import-Certificate -FilePath $certPath `
            -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
    }

    Write-Host "`n[1/8] Running baseline" -ForegroundColor Cyan

    python runner_commercial.py --baseline
    $code = $LASTEXITCODE

    $results += [PSCustomObject]@{
        Extension = "baseline"
        ExitCode = $code
    }

    if ($code -ne 0) {
        throw "Baseline runner failed. Inspect the output before continuing."
    }

    $i = 2

    foreach ($slug in $order) {
        Write-Host "`n[$i/8] Testing $slug" -ForegroundColor Cyan

        $entry = $inventory |
            Where-Object { $_.Extension -eq $slug } |
            Select-Object -First 1

        $path = "commercial_extensions\$slug"

        if (-not $entry -or -not (Test-Path "$path\manifest.json")) {
            Write-Warning "Missing extension: $slug"
            $i++
            continue
        }

        python runner_commercial.py `
            --extension-dir $path `
            --slug $slug `
            --expected-id $entry.ID

        $code = $LASTEXITCODE

        $results += [PSCustomObject]@{
            Extension = $slug
            Version = $entry.Version
            ID = $entry.ID
            ExitCode = $code
        }

        if ($code -ne 0) {
            Write-Warning "$slug runner returned exit code $code"
        }

        $results |
            Export-Csv "$batchDir\batch_status.csv" -NoTypeInformation

        $i++
        Start-Sleep -Seconds 3
    }
}
finally {
    if (-not $alreadyTrusted) {
        Remove-Item "Cert:\CurrentUser\Root\$thumbprint" `
            -ErrorAction SilentlyContinue
    }

    $results |
        Export-Csv "$batchDir\batch_status.csv" -NoTypeInformation

    Write-Host "`nCertificate still trusted:"
    Test-Path "Cert:\CurrentUser\Root\$thumbprint"

    $results | Format-Table -AutoSize

    Write-Host "Batch evidence: $batchDir"
}
