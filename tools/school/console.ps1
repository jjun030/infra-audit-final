# Helpers for evidence consoles. They only open and close consoles created by this work folder.
$script:Work = Join-Path $env:LOCALAPPDATA 'DKU-InfraAudit\work'

function Close-EvidenceConsole([string]$Script) {
    $pattern = 'DKU-InfraAudit\\work\\' + [regex]::Escape($Script)
    $all = @(Get-CimInstance Win32_Process)
    $roots = @($all | Where-Object { $_.Name -eq 'conhost.exe' -and $_.CommandLine -match $pattern })
    foreach ($root in $roots) {
        $children = @($all | Where-Object { $_.ParentProcessId -eq $root.ProcessId -and $_.CreationDate -ge $root.CreationDate })
        foreach ($child in $children) {
            $grand = @($all | Where-Object { $_.ParentProcessId -eq $child.ProcessId -and $_.CreationDate -ge $child.CreationDate })
            foreach ($item in ($grand + $child)) {
                try { Stop-Process -Id $item.ProcessId -Force -Confirm:$false -ErrorAction Stop } catch {}
            }
        }
    }
}

function Open-EvidenceConsole([string]$Script, [string]$Arguments = '') {
    $line = 'cmd.exe /d /c "' + (Join-Path $script:Work $Script) + '" ' + $Arguments
    Start-Process "$env:SystemRoot\System32\conhost.exe" -ArgumentList $line.Trim()
}

function Save-EvidenceConsole([string]$Title, [string]$Path) {
    python -I (Join-Path $script:Work 'capture_window.py') $Title $Path
}
