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

$previous = gh api 'repos/ensomniac/codex-ui/releases?per_page=100' | ConvertFrom-Json |
    ForEach-Object { $_ } | Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt [version]$version } |
    Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) { throw 'Previous stable release missing' }
$priorVersion = $previous.tag_name.Substring(1)
function Verify-Upgrade($Cli, $PreviousPython = $null) {
    if ((& $Cli --version) -ne "codex-ui $priorVersion") { throw "Missing previous version in $Cli" }
    if ($PreviousPython -and [version]$priorVersion -lt [version]'2.2.1') {
        # Older pip-built Windows launchers cannot replace their own running
        # executable. Run that release's updater with its owning interpreter.
        $upgrade = & $PreviousPython -m codex_ui upgrade | ConvertFrom-Json
    } else {
        $upgrade = & $Cli upgrade | ConvertFrom-Json
    }
    if ($LASTEXITCODE -or -not $upgrade.updated -or $upgrade.installed_version -ne $version) { throw "Upgrade from $priorVersion failed in $Cli" }
    Verify-CLI $Cli
}
$oldWheel = ($previous.assets | Where-Object name -like '*.whl').browser_download_url
$pyEnv = Join-Path $dir 'pip-env'
uv venv --seed --python 3.12 $pyEnv
if ($LASTEXITCODE) { throw 'Failed creating pip environment' }
& "$pyEnv\Scripts\python.exe" -m pip install $oldWheel
if ($LASTEXITCODE) { throw 'Previous pip release installation failed' }
Verify-Upgrade "$pyEnv\Scripts\codex-ui.exe" "$pyEnv\Scripts\python.exe"

$env:PIPX_HOME = Join-Path $dir 'pipx'
$env:PIPX_BIN_DIR = Join-Path $dir 'pipx-bin'
uv tool run --from pipx pipx install --python (uv python find 3.12) $oldWheel
if ($LASTEXITCODE) { throw 'Previous pipx release installation failed' }
Verify-Upgrade (Join-Path $env:PIPX_BIN_DIR 'codex-ui.exe') (Join-Path $env:PIPX_HOME 'venvs\ensomniac-codex-ui\Scripts\python.exe')

# Exercise the previous npm bridge, then install the new tarball into the same prefix.
$npmDir = Join-Path $dir 'npm'
$env:CODEX_UI_NODE_RUNTIME = Join-Path $dir 'node-runtime'
$oldTarball = ($previous.assets | Where-Object name -like '*.tgz').browser_download_url
npm.cmd install --global --prefix $npmDir $oldTarball
if ($LASTEXITCODE) { throw 'Previous npm release installation failed' }
Verify-Upgrade (Join-Path $npmDir 'codex-ui.cmd') (Join-Path $env:CODEX_UI_NODE_RUNTIME 'Scripts\python.exe')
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
$bucketUrl = 'https://github.com/ensomniac/codex-ui'
$priorScoop = $previous.assets | Where-Object name -eq 'codex-ui-scoop.json'
if ($priorScoop) {
    # Replay the public bucket advancing from the previous tag to this release.
    $mirror = Join-Path $dir 'bucket-history'
    git clone --quiet $bucketUrl $mirror
    if ($LASTEXITCODE) { throw 'Cannot clone public release bucket' }
    git -C $mirror checkout --quiet -B main $previous.tag_name
    if ($LASTEXITCODE) { throw 'Cannot select previous public bucket' }
    $bucketUrl = ([uri]$mirror).AbsoluteUri
}
& $scoop bucket add codex-ui $bucketUrl
if ($LASTEXITCODE) { throw 'Scoop bucket installation failed' }
& $scoop install codex-ui/codex-ui
if ($LASTEXITCODE) { throw 'Scoop installation failed' }
$scoopCli = Join-Path $scoopRoot 'shims\codex-ui.exe'
if ($priorScoop) {
    if ((& $scoopCli --version) -ne "codex-ui $priorVersion") { throw 'Previous Scoop package did not start' }
    git -C $mirror merge --quiet --ff-only $release.tag_name
    if ($LASTEXITCODE) { throw 'Cannot advance public bucket' }
    & $scoop update
    if ($LASTEXITCODE) { throw 'Scoop bucket update failed' }
    & $scoop update codex-ui
    if ($LASTEXITCODE) { throw 'Scoop package upgrade failed' }
}
Verify-CLI $scoopCli

# WinGet verifies the executable digest from the first-party release manifest.
if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
    Install-Module Microsoft.WinGet.Client -Scope CurrentUser -Force -Repository PSGallery
    Repair-WinGetPackageManager -AllUsers
}
winget settings --enable LocalManifestFiles
if ($LASTEXITCODE) { throw 'Could not enable local manifests on the test runner' }
$manifest = Join-Path $dir 'codex-ui-winget.yaml'
Invoke-WebRequest ($release.assets | Where-Object name -eq 'codex-ui-winget.yaml').browser_download_url -OutFile $manifest
$previousManifest = $previous.assets | Where-Object name -eq 'codex-ui-winget.yaml'
$winGetCli = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\codex-ui.exe'
if ($previousManifest) {
    $priorManifest = Join-Path $dir 'previous-winget.yaml'
    Invoke-WebRequest $previousManifest.browser_download_url -OutFile $priorManifest
    winget install --manifest $priorManifest --dependency-source winget --accept-package-agreements --accept-source-agreements --disable-interactivity
    if ($LASTEXITCODE) { throw "Previous WinGet installation returned $LASTEXITCODE" }
    Verify-Upgrade $winGetCli
    winget upgrade --manifest $manifest --accept-package-agreements --accept-source-agreements --disable-interactivity
} else {
    winget install --manifest $manifest --dependency-source winget --accept-package-agreements --accept-source-agreements --disable-interactivity
}
if ($LASTEXITCODE) { throw "WinGet returned $LASTEXITCODE" }
Verify-CLI $winGetCli
