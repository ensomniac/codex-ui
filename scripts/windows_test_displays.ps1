# Provision a second monitor only on the disposable GitHub-hosted acceptance VM.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'This fixture requires a disposable hosted runner.'
}
$dir = Join-Path $env:RUNNER_TEMP 'codex-ui-display-fixture'
New-Item $dir -ItemType Directory -Force | Out-Null
function Fetch-Verified($Url, $File, $Hash) {
    Write-Host "Fetching $File"
    Invoke-WebRequest $Url -OutFile $File -ConnectionTimeoutSeconds 20 -OperationTimeoutSeconds 120
    if ((Get-FileHash $File -Algorithm SHA256).Hash -ne $Hash) { throw "Unexpected digest for $File" }
}
$driver = Join-Path $dir 'driver.zip'
Fetch-Verified 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/download/25.7.23/VirtualDisplayDriver-x86.Driver.Only.zip' $driver 'e24210692b442b39af763536330ce78b423f19342b7a7792c26de3944e418b3a'
Expand-Archive $driver -DestinationPath $dir
$files = Join-Path $dir 'VirtualDisplayDriver'
$signature = Get-AuthenticodeSignature "$files\mttvdd.cat"
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'SignPath Foundation') { throw 'Display driver catalog signature failed' }
$wdk = Join-Path $dir 'wdk.zip'
Fetch-Verified 'https://api.nuget.org/v3-flatcontainer/microsoft.windows.wdk.x64/10.0.26100.4204/microsoft.windows.wdk.x64.10.0.26100.4204.nupkg' $wdk '829fcd80aff6850e72193d56ef5d9c59414c8aa32aa4cb366419b146f4b6cf6a'
$zip = [IO.Compression.ZipFile]::OpenRead($wdk)
try {
    $entry = $zip.Entries | Where-Object FullName -like '*/x64/devcon.exe' | Select-Object -First 1
    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$dir\devcon.exe", $true)
} finally { $zip.Dispose() }
New-Item 'C:\VirtualDisplayDriver' -ItemType Directory -Force | Out-Null
[xml]$config = Get-Content "$files\vdd_settings.xml" -Raw
foreach ($mode in @($config.vdd_settings.resolutions.resolution)) {
    if ($mode.width -ne '3840') { $mode.ParentNode.RemoveChild($mode) | Out-Null }
}
$config.Save('C:\VirtualDisplayDriver\vdd_settings.xml')
# Windows prompts for a first-time device publisher even after validating
# the catalog. Preselect this verified leaf only for the duration of installation.
$publishers = [Security.Cryptography.X509Certificates.X509Store]::new('TrustedPublisher', 'LocalMachine')
$publishers.Open('ReadWrite')
$alreadyPresent = $publishers.Certificates.Thumbprint -contains $signature.SignerCertificate.Thumbprint
try {
    if (-not $alreadyPresent) { $publishers.Add($signature.SignerCertificate) }
    $install = Start-Process "$dir\devcon.exe" -ArgumentList @('install', "`"$files\MttVDD.inf`"", 'Root\MttVDD') -NoNewWindow -PassThru
    if (-not $install.WaitForExit(90000)) {
        Get-Content "$env:SystemRoot\inf\setupapi.dev.log" -Tail 50
        throw 'Timed out installing the signed display driver'
    }
    if ($install.ExitCode -ne 0) { throw "Display driver installation returned $($install.ExitCode)" }
} finally {
    if (-not $alreadyPresent) { $publishers.Remove($signature.SignerCertificate) }
    $publishers.Close()
}
Start-Process DisplaySwitch.exe -ArgumentList '/extend'
Start-Sleep -Seconds 3
Get-PnpDevice -Class Display | Format-Table Status,FriendlyName -AutoSize

# Use the upstream release only in this disposable display fixture.
$scaleTool = Join-Path $dir 'SetDpi.exe'
Fetch-Verified 'https://github.com/imniko/SetDPI/releases/download/v1.0/SetDpi.exe' $scaleTool '31f9a42027c8f936c114e4c200f05b0677affa93ab035801c0c2ab02fbf7dba1'
& $scaleTool 150 2
Start-Sleep -Seconds 2
