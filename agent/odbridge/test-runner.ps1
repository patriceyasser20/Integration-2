# Profound test runner for the Open Dental helper (ProfoundOD.exe).
#
# Start it once in a PowerShell window in the project folder:
#     powershell -ExecutionPolicy Bypass -File .\agent\odbridge\test-runner.ps1
# It waits for request files in agent\odbridge\requests\ and runs ONLY:
#     build                         -> agent\odbridge\build.cmd
#     ProfoundOD check | ui-<name> ... -> agent\odbridge\ProfoundOD.exe with "check" or one of its ui- test commands
#     (any ui- command, so new test commands work without restarting this runner)
# Anything else is refused. The output goes to agent\odbridge\results\<request name>.txt, and every run shows here.
# Never the setup commands (they ask for passwords). Stop it with Ctrl+C.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$req = Join-Path $here "requests"
$res = Join-Path $here "results"
New-Item -ItemType Directory -Force -Path $req, $res | Out-Null

function Split-Args([string]$text) {
    $list = @()
    foreach ($m in [regex]::Matches($text, '"([^"]*)"|(\S+)')) {
        if ($m.Groups[1].Success) { $list += $m.Groups[1].Value } else { $list += $m.Groups[2].Value }
    }
    return ,$list
}

Write-Host "Profound test runner: waiting for requests in $req  (Ctrl+C to stop)" -ForegroundColor Cyan
while ($true) {
    foreach ($f in (Get-ChildItem -Path $req -Filter *.txt -ErrorAction SilentlyContinue | Sort-Object Name)) {
      try {
        $name = $f.BaseName
        $out = Join-Path $res "$name.txt"
        $line = ""
        try { $line = ([IO.File]::ReadAllText($f.FullName)).Trim() } catch { Start-Sleep -Milliseconds 500; continue }
        Remove-Item -LiteralPath $f.FullName -Force
        $started = Get-Date
        Write-Host ""
        Write-Host ("[" + $started.ToString("HH:mm:ss") + "] " + $name + ": " + $line) -ForegroundColor Yellow
        $text = ""
        $code = -1
        if ($line -notmatch '^[A-Za-z0-9 :\-\."]+$') {
            $text = "REFUSED: only letters, digits, spaces, : - . and quotes are allowed"
        }
        elseif ($line -eq "build") {
            $text = (& cmd.exe /c "`"$here\build.cmd`"" 2>&1 | Out-String)
            $code = $LASTEXITCODE
        }
        else {
            $parts = Split-Args $line
            if ($parts.Count -lt 2 -or $parts[0] -ne "ProfoundOD" -or ($parts[1] -ne "check" -and $parts[1] -notmatch '^ui-[a-z]+$')) {
                $text = "REFUSED: only build, ProfoundOD check, or ProfoundOD ui-<test command>"
            }
            else {
                $rest = $parts[1..($parts.Count - 1)]
                $text = (& (Join-Path $here "ProfoundOD.exe") @rest 2>&1 | Out-String)
                $code = $LASTEXITCODE
            }
        }
        $secs = [int]((Get-Date) - $started).TotalSeconds
        # plain joining: the output can hold { } (e.g. "Open Dental {Profound}"), which -f would read as format codes
        $body = "request: " + $line + "`r`nfinished: " + (Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + " after " + $secs + " s, exit code " + $code + "`r`n`r`n" + $text
        [IO.File]::WriteAllText($out, $body)
        Write-Host $text
        Write-Host ("[" + (Get-Date).ToString("HH:mm:ss") + "] done (" + $secs + " s, exit code " + $code + ") -> " + $out) -ForegroundColor Green
      }
      catch {
        Write-Host ("runner problem with " + $f.Name + ": " + $_.Exception.Message) -ForegroundColor Red
        try { [IO.File]::WriteAllText((Join-Path $res ($f.BaseName + ".txt")), "RUNNER PROBLEM: " + $_.Exception.Message) } catch { }
      }
    }
    Start-Sleep -Seconds 2
}
