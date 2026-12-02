# The hosted ARM image starts with a first-run Windows welcome app in front.
# This fixture runs only on disposable CI desktops, before creating test windows.
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Expected a disposable hosted runner' }
$session = (Get-Process -Id $PID).SessionId
Get-Process WWAHost -ErrorAction SilentlyContinue |
    Where-Object { $_.SessionId -eq $session } |
    ForEach-Object { Write-Host "Dismissing runner welcome window '$($_.MainWindowTitle)'"; Stop-Process -Id $_.Id }
exit 0
