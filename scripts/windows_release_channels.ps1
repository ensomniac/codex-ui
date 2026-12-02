# Exercise the public package-manager entry points on fresh hosted Windows machines.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Requires a disposable hosted runner' }
$dir = Join-Path $env:RUNNER_TEMP 'codex-ui-channels'
New-Item $dir -ItemType Directory -Force | Out-Null
$release = gh api repos/ensomniac/codex-ui/releases/latest | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Cannot read the release' }
$version = $release.tag_name.Substring(1)
function Verify-CLI($Cli) {
    $actual = & $Cli --version
    if ($LASTEXITCODE -or $actual -ne "codex-ui $version") { throw "Expected $version from $Cli, got $actual" }
    $doctor = & $Cli doctor | ConvertFrom-Json
    if ($LASTEXITCODE -or -not $doctor.ok -or -not $doctor.input_desktop_available) { throw "Desktop check failed for $Cli" }
    $upgrade = & $Cli upgrade --check | ConvertFrom-Json
    if ($LASTEXITCODE -or $upgrade.update_available) { throw "Update check failed for $Cli" }
    Write-Host "Verified $Cli version $version"
}

$env:UV_TOOL_DIR = Join-Path $dir 'powershell-tools'
$env:UV_TOOL_BIN_DIR = Join-Path $dir 'powershell-bin'
& "$PSScriptRoot\..\install.ps1"
Verify-CLI (Join-Path $env:UV_TOOL_BIN_DIR 'codex-ui.exe')

# npm's published tarball embeds the matching wheel, including on Windows.
$npmDir = Join-Path $dir 'npm'
$env:CODEX_UI_NODE_RUNTIME = Join-Path $dir 'node-runtime'
$tarball = ($release.assets | Where-Object name -eq "ensomniac-codex-ui-$version.tgz").browser_download_url
npm.cmd install --global --prefix $npmDir $tarball
if ($LASTEXITCODE) { throw 'npm installation failed' }
Verify-CLI (Join-Path $npmDir 'codex-ui.cmd')

# Scoop runs from a clean root, with its real uv dependency and command shim.
$scoopScript = Join-Path $dir 'scoop-install.ps1'
Invoke-WebRequest 'https://raw.githubusercontent.com/ScoopInstaller/Install/e983215f03f87e63e341337fe106fb5fc9c35bd1/install.ps1' -OutFile $scoopScript
$scoopRoot = Join-Path $dir 'scoop'
& $scoopScript -RunAsAdmin -ScoopDir $scoopRoot
$scoop = Join-Path $scoopRoot 'shims\scoop.cmd'
& $scoop bucket add codex-ui https://github.com/ensomniac/codex-ui
if ($LASTEXITCODE) { throw 'Scoop bucket installation failed' }
& $scoop install codex-ui/codex-ui
if ($LASTEXITCODE) { throw 'Scoop installation failed' }
Verify-CLI (Join-Path $scoopRoot 'shims\codex-ui.exe')

# WinGet verifies the executable digest from the first-party release manifest.
if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
    Install-Module Microsoft.WinGet.Client -Scope CurrentUser -Force -Repository PSGallery
    Repair-WinGetPackageManager -AllUsers
}
winget settings --enable LocalManifestFiles
if ($LASTEXITCODE) { throw 'Could not enable local manifests on the test runner' }
$manifest = Join-Path $dir 'codex-ui-winget.yaml'
Invoke-WebRequest ($release.assets | Where-Object name -eq 'codex-ui-winget.yaml').browser_download_url -OutFile $manifest
winget install --manifest $manifest --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity
if ($LASTEXITCODE) { throw "WinGet installation returned $LASTEXITCODE" }
Verify-CLI (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\codex-ui.exe')
