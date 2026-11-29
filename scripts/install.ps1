# Orriven one-line installer for Windows (PowerShell).
# Usage:
#   powershell -c "irm https://raw.githubusercontent.com/HiItsRage/orriven/main/scripts/install.ps1 | iex"

param(
    [string]$Version = $(if ($env:ORRIVEN_VERSION) { $env:ORRIVEN_VERSION } else { "latest" }),
    [string]$Extras = $(if ($env:ORRIVEN_EXTRAS) { $env:ORRIVEN_EXTRAS } else { "all" }),
    [ValidateSet("auto", "native", "pypi")]
    [string]$Source = $(if ($env:ORRIVEN_INSTALL_SOURCE) { $env:ORRIVEN_INSTALL_SOURCE } else { "auto" })
)

$ErrorActionPreference = "Stop"
$Repo = "HiItsRage/orriven"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
} catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
}

function Write-Step([string]$msg) {
    Write-Host "==> $msg" -ForegroundColor Cyan
}

function Add-ToUserPath([string]$dirPath, [switch]$Prepend) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    $normTarget = $dirPath.TrimEnd('\')
    $parts = @($userPath -split ';' | Where-Object { $_ -and $_.Trim() -ne "" })
    $filtered = @($parts | Where-Object { $_.TrimEnd('\') -ine $normTarget })
    if ($Prepend) {
        $desired = @($dirPath) + $filtered
    } elseif ($filtered.Count -lt $parts.Count) {
        $desired = $parts
    } else {
        $desired = $parts + $dirPath
    }
    if (($desired -join ';') -ne ($parts -join ';')) {
        [Environment]::SetEnvironmentVariable("Path", ($desired -join ';'), "User")
        Write-Step "Updated User PATH with $dirPath"
    }
    $sessionParts = @($env:Path -split ';' | Where-Object { $_ -and $_.Trim() -ne "" -and $_.TrimEnd('\') -ine $normTarget })
    $env:Path = (@($dirPath) + $sessionParts) -join ';'
}

function Test-UrlOk([string]$url) {
    try {
        $resp = Invoke-WebRequest -Uri $url -Method Head -UseBasicParsing -TimeoutSec 10
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Verify-Sha256([string]$filePath, [string]$fileName, [string]$sumsPath) {
    if (-not (Test-Path $sumsPath)) { return }
    $line = Get-Content $sumsPath | Where-Object { $_ -match "(?:^|\s)(\./)?$([regex]::Escape($fileName))$" } | Select-Object -First 1
    if (-not $line) { return }
    $expected = ($line -split '\s+')[0].ToLowerInvariant()
    $actual = (Get-FileHash -LiteralPath $filePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        throw "Checksum mismatch for $fileName (expected $expected, got $actual)"
    }
    Write-Step "Verified SHA256 checksum for $fileName"
}

function Install-NativeWindows {
    $verClean = $Version.TrimStart('v')
    $apiUrl = if ($Version -eq "latest") {
        "https://api.github.com/repos/$Repo/releases/latest"
    } else {
        "https://api.github.com/repos/$Repo/releases/tags/v$verClean"
    }

    try {
        $release = Invoke-RestMethod -Uri $apiUrl -Headers @{ "User-Agent" = "Orriven-Installer" } -TimeoutSec 15
    } catch {
        return $false
    }

    $zipAsset = $release.assets | Where-Object { $_.name -match '^orriven-v.*-windows-x86_64\.zip$' } | Select-Object -First 1
    if (-not $zipAsset) { return $false }

    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("orriven-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
    try {
        $zipPath = Join-Path $tmpDir $zipAsset.name
        Write-Step "Downloading standalone Windows bundle $($zipAsset.name)..."
        Invoke-WebRequest -Uri $zipAsset.browser_download_url -OutFile $zipPath -UseBasicParsing

        $sumsAsset = $release.assets | Where-Object { $_.name -eq "SHA256SUMS.txt" } | Select-Object -First 1
        if ($sumsAsset) {
            $sumsPath = Join-Path $tmpDir "SHA256SUMS.txt"
            Invoke-WebRequest -Uri $sumsAsset.browser_download_url -OutFile $sumsPath -UseBasicParsing
            Verify-Sha256 $zipPath $zipAsset.name $sumsPath
        }

        $installRoot = Join-Path $env:LOCALAPPDATA "Programs\Orriven"
        $stageDir = Join-Path $tmpDir "extracted"
        Expand-Archive -LiteralPath $zipPath -DestinationPath $stageDir -Force
        $bundleSrc = Join-Path $stageDir "orriven"
        if (-not (Test-Path (Join-Path $bundleSrc "orriven.exe"))) {
            throw "Unexpected archive layout inside $($zipAsset.name)"
        }
        if (Test-Path $installRoot) {
            Remove-Item -LiteralPath $installRoot -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $installRoot | Out-Null
        Copy-Item -Path (Join-Path $bundleSrc "*") -Destination $installRoot -Recurse -Force
        Add-ToUserPath $installRoot -Prepend
        Write-Step "Installed standalone Orriven executable to $installRoot\orriven.exe"
        return $true
    } finally {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Install-ViaPyPI {
    $verClean = $Version.TrimStart('v')
    $pypiUrl = if ($Version -eq "latest") {
        "https://pypi.org/pypi/orriven/json"
    } else {
        "https://pypi.org/pypi/orriven/$verClean/json"
    }
    if (-not (Test-UrlOk $pypiUrl)) { return $false }

    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Step "Bootstrapping isolated Python package runner (uv)..."
        Invoke-RestMethod "https://astral.sh/uv/install.ps1" | Invoke-Expression
        $localBin = Join-Path $env:USERPROFILE ".local\bin"
        $cargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
        $env:Path = "$localBin;$cargoBin;$env:Path"
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "Failed to locate uv after bootstrap."
    }

    $pkgSpec = if (-not $Extras -or $Extras -eq "none") { "orriven" } else { "orriven[$Extras]" }
    if ($Version -ne "latest") {
        $pkgSpec = "$pkgSpec==$verClean"
    }

    Write-Step "Installing $pkgSpec from PyPI..."
    uv tool install --python 3.13 --upgrade $pkgSpec
    uv tool update-shell | Out-Null
    $localBin = Join-Path $env:USERPROFILE ".local\bin"
    if (Test-Path $localBin) {
        Add-ToUserPath $localBin
    }
    return $true
}

$installed = $false
if ($Source -eq "native") {
    $installed = Install-NativeWindows
    if (-not $installed) { throw "No standalone Windows release archive found on GitHub Releases." }
} elseif ($Source -eq "pypi") {
    $installed = Install-ViaPyPI
    if (-not $installed) { throw "Orriven package was not found on PyPI." }
} else {
    $installed = Install-NativeWindows
    if (-not $installed) {
        $installed = Install-ViaPyPI
    }
    if (-not $installed) {
        throw "Could not find a published GitHub Release or PyPI package for $Repo."
    }
}

$cmd = Get-Command orriven -ErrorAction SilentlyContinue
if ($cmd) {
    & $cmd.Source --version
}
Write-Host ""
Write-Host "Ready! Run:" -ForegroundColor Green
Write-Host "  orriven           # Start terminal workbench"
Write-Host "  orriven ui --open # Open web workbench & Simulation Lab"
