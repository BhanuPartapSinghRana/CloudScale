# Temporarily give the two local benchmark processes a modest scheduling preference.
[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int]$Port = 8080,
    [ValidateRange(2,5)][int]$Runs = 3,
    [ValidateSet(100,200,500)][int]$Rate = 100,
    [switch]$FindLimit,
    [switch]$FinishBracket,
    [switch]$NoControl
)
$ErrorActionPreference = 'Stop'
if ($FinishBracket -and ($Rate -ne 500 -or $FindLimit -or $NoControl)) {
    throw 'Use -FinishBracket only with -Rate 500 after a time-limited search.'
}
if ($NoControl -and ($Rate -ne 500 -or $FindLimit)) {
    throw 'Use -NoControl only for the repeated 500 RPS test.'
}
$root = Split-Path -Parent $PSScriptRoot
$python = (Resolve-Path -LiteralPath (Join-Path $root '.venv\Scripts\python.exe')).Path
$runner = Join-Path $root 'tests\capacity.py'
$listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $Port -State Listen
$server = Get-Process -Id $listener.OwningProcess
$process = Get-CimInstance Win32_Process -Filter "ProcessId=$($server.Id)"
$launcher = Get-CimInstance Win32_Process -Filter "ProcessId=$($process.ParentProcessId)"
$entry = '(?:^|[ "\\/])(?:app[\\/]server|scripts[\\/](?:native_)?demo)\.py"?\s*$'
if ($server.ProcessName -ne 'python' -or $process.CommandLine -notmatch $entry -or
    ($process.ExecutablePath -ne $python -and $launcher.ExecutablePath -ne $python)) {
    throw 'Expected this project venv running the CloudScale demo on loopback.'
}
if ($process.CommandLine -match 'native_demo\.py"?\s*$') {
    # Granian binds the listener in the supervisor, then passes that socket
    # to a single Python WSGI worker. Prefer only that verified child.
    $workers = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($server.Id)" |
        Where-Object { $_.ExecutablePath -eq $process.ExecutablePath -and
            $_.CommandLine -match "spawn_main\(parent_pid=$($server.Id)," -and
            $_.CommandLine -match '--multiprocessing-fork' })
    if ($workers.Count -ne 1) { throw 'Expected one Granian worker for this demo.' }
    $server = Get-Process -Id $workers[0].ProcessId
}
$demo = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/overview?minutes=15" -TimeoutSec 10 -MaximumRedirection 0
if ($demo.environment -ne 'local' -or $demo.database -ne 'SQLite' -or $demo.sample -ne $true) {
    throw 'Only the local SQLite sample is supported.'
}
$original = $server.PriorityClass
if ($original -notin @('Normal','AboveNormal')) {
    throw 'The server has a custom priority. Run the regular capacity command instead.'
}
try {
    $server.PriorityClass = 'AboveNormal'
    Write-Host "Local demo priority $($server.PriorityClass)"
    if ($FinishBracket) {
        & $python $runner --port $Port --finish-bracket --prefer-cpu
    } elseif ($FindLimit) {
        & $python $runner --port $Port --find-limit $Rate --prefer-cpu
    } elseif ($NoControl) {
        & $python $runner --port $Port --repeat-500 $Runs --no-control --prefer-cpu
    } else {
        & $python $runner --port $Port "--repeat-$Rate" $Runs --prefer-cpu
    }
    $result = $LASTEXITCODE
} finally {
    if (-not $server.HasExited) {
        $server.PriorityClass = $original
        $server.Refresh()
        Write-Host "Restored demo priority $($server.PriorityClass)"
    }
}
exit $result
