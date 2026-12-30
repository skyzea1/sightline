# Exercise the actual binaries in an isolated profile on a disposable Windows runner.
param([Parameter(Mandatory)][string]$Tag)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Requires a disposable GitHub-hosted Windows runner' }
$work = Join-Path $env:RUNNER_TEMP "Sightline-$([guid]::NewGuid())"
New-Item -Type Directory $work | Out-Null
$env:LOCALAPPDATA = $work
$portable = (Resolve-Path "dist\Sightline-$Tag-Portable.exe").Path
$setup = (Resolve-Path "dist\Sightline-$Tag-Setup.exe").Path
$installed = Join-Path $work 'Installed\Sightline.exe'

function Test-SightlineBinary([string]$Exe) {
    $out = Join-Path $work "$([guid]::NewGuid()).txt"
    $p = Start-Process -FilePath $Exe -ArgumentList "--self-test", ('"' + $out + '"') -PassThru
    if (!$p.WaitForExit(20000)) { $p.Kill(); throw "Self-test timed out" }
    if ($p.ExitCode -or !(Test-Path $out)) { throw "Self-test failed ($($p.ExitCode))" }
    Get-Content $out
    if (!(Select-String -Quiet -SimpleMatch -Pattern "Sightline $Tag Windows x64" -Path $out)) { throw "Wrong version" }
}

function Get-SightlinePerformance([string]$Exe) {
    $env:SIGHTLINE_STARTUP_TRACE = '1'
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $p = [System.Diagnostics.Process]::Start($Exe)
    $launch = $watch.Elapsed.TotalMilliseconds
    try {
        do {
            $p.Refresh()
            if ($p.HasExited) {
                $crash = Join-Path $work 'Sightline\logs\crash.log'
                if (Test-Path $crash) { Write-Host (Get-Content -Raw $crash) }
                throw "Exited before first window ($($p.ExitCode))"
            }
            if ($p.MainWindowHandle -ne 0 -and $p.MainWindowTitle -eq 'Sightline') { break }
            if ($watch.ElapsedMilliseconds -gt 15000) { throw "First window timed out" }
            [Threading.Thread]::Sleep(5)
        } while ($true)
        $startup = $watch.Elapsed.TotalMilliseconds
        Start-Sleep -Seconds 5
        $p.Refresh()
        if ($p.HasExited -or !$p.Responding) { throw "App did not remain responsive" }
        $trace = Join-Path $work 'Sightline\startup.json'
        if (!(Test-Path $trace)) { throw "Deferred initialization never completed" }
        Write-Host "Process.Start returned after $([math]::Round($launch, 2)) ms"
        Write-Host "Elapsed since Rust main (ms): $(Get-Content -Raw $trace)"
        return [ordered]@{
            exe_bytes = (Get-Item $Exe).Length
            first_visible_window_ms = [math]::Round($startup, 2)
            idle_working_set_bytes = $p.WorkingSet64
            idle_private_bytes = $p.PrivateMemorySize64
        }
    } finally {
        if (!$p.HasExited) { $p.Kill(); $p.WaitForExit() }
        $p.Dispose()
        Remove-Item Env:SIGHTLINE_STARTUP_TRACE
    }
}

$metrics = Get-SightlinePerformance $portable
$metrics | ConvertTo-Json | Tee-Object -FilePath dist\measurements.json
$metrics | ConvertTo-Json >> $env:GITHUB_STEP_SUMMARY
Test-SightlineBinary $portable
$installDir = Split-Path $installed
$proc = Start-Process -FilePath $setup -ArgumentList '/SILENT', '/CLOSEAPPLICATIONS', '/FORCECLOSEAPPLICATIONS', '/NORESTART', '/SUPPRESSMSGBOXES', ('/DIR="' + $installDir + '"') -PassThru
if (!$proc.WaitForExit(90000)) { $proc.Kill(); throw 'Setup timed out' }
if ($proc.ExitCode -ne 0) { throw "Installer failed ($($proc.ExitCode))" }
if ((Get-FileHash $installed).Hash -cne (Get-FileHash $portable).Hash) { throw 'Installed image differs' }
Start-Sleep -Seconds 3
$app = Get-Process -Name Sightline -ErrorAction SilentlyContinue | Where-Object Path -eq $installed
if (!$app -or !$app.MainWindowHandle) { throw 'Silent setup did not relaunch the application' }
$app.Kill()
$app.WaitForExit()
Test-SightlineBinary $installed
if ($metrics.exe_bytes -ge 20000000 -or $metrics.idle_working_set_bytes -ge 40000000 -or $metrics.first_visible_window_ms -ge 500) {
    throw 'Release target missed. Inspect measurements.json in the step output.'
}
