# Provision a second monitor only on the disposable GitHub-hosted acceptance VM.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'This fixture requires a disposable hosted runner.'
}
$dir = Join-Path $env:RUNNER_TEMP 'codex-ui-display-fixture'
New-Item $dir -ItemType Directory -Force | Out-Null
function Fetch-Verified($Url, $File, $Hash) {
    Invoke-WebRequest $Url -OutFile $File
    if ((Get-FileHash $File -Algorithm SHA256).Hash -ne $Hash) { throw "Unexpected digest for $File" }
}
$driver = Join-Path $dir 'driver.zip'
Fetch-Verified 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases/download/25.7.23/VirtualDisplayDriver-x86.Driver.Only.zip' $driver 'e24210692b442b39af763536330ce78b423f19342b7a7792c26de3944e418b3a'
Expand-Archive $driver -DestinationPath $dir
$files = Join-Path $dir 'VirtualDisplayDriver'
if ((Get-AuthenticodeSignature "$files\mttvdd.cat").Status -ne 'Valid') { throw 'Display driver catalog signature failed' }
$wdk = Join-Path $dir 'wdk.zip'
Fetch-Verified 'https://api.nuget.org/v3-flatcontainer/microsoft.windows.wdk.x64/10.0.26100.4204/microsoft.windows.wdk.x64.10.0.26100.4204.nupkg' $wdk '829fcd80aff6850e72193d56ef5d9c59414c8aa32aa4cb366419b146f4b6cf6a'
$zip = [IO.Compression.ZipFile]::OpenRead($wdk)
try {
    $entry = $zip.Entries | Where-Object FullName -like '*/x64/devcon.exe' | Select-Object -First 1
    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$dir\devcon.exe", $true)
} finally { $zip.Dispose() }
New-Item 'C:\VirtualDisplayDriver' -ItemType Directory -Force | Out-Null
Copy-Item "$files\vdd_settings.xml" 'C:\VirtualDisplayDriver\vdd_settings.xml'
& "$dir\devcon.exe" install "$files\MttVDD.inf" 'Root\MttVDD'
if ($LASTEXITCODE -ne 0) { throw "Display driver installation returned $LASTEXITCODE" }
Start-Process DisplaySwitch.exe -ArgumentList '/extend' -Wait
Start-Sleep -Seconds 3
Get-PnpDevice -Class Display | Format-Table Status,FriendlyName -AutoSize
