# Run one step in a visible console, screenshot that window, keep PNG + TXT.
. ([scriptblock]::Create([IO.File]::ReadAllText("$env:LOCALAPPDATA\DKU-InfraAudit\work\console.ps1")))
$script:RepoRoot = if ($env:AUDITLAB_ROOT) { $env:AUDITLAB_ROOT } else { (Get-Content -LiteralPath (Join-Path $script:Work 'repo-root.txt') -Encoding UTF8 -TotalCount 1).Trim() }
$script:EvidenceDir = Join-Path $script:RepoRoot 'evidence\school'
$script:ExtraDir = Join-Path $script:EvidenceDir 'extra'
if (-not (Test-Path -LiteralPath $script:ExtraDir)) { New-Item -ItemType Directory -Path $script:ExtraDir | Out-Null }

function Invoke-Evidence([string]$Label, [string]$Command, [int]$Limit = 300, [switch]$Extra, [int]$ShotEvery = 0) {
    $done = Join-Path $script:Work "show_$Label.done"
    if (Test-Path -LiteralPath $done) { "skip $Label (already recorded)"; return }
    Open-EvidenceConsole 'run-show.cmd' "$Label $Command"
    $i = 0; $n = 0
    while (-not (Test-Path -LiteralPath $done) -and $i -lt $Limit) {
        Start-Sleep -Seconds 1; $i++
        if ($ShotEvery -gt 0 -and $i % $ShotEvery -eq 0) {
            $n++
            Save-EvidenceConsole "auditlab-show-$Label" (Join-Path $script:ExtraDir ('{0}_progress{1:D2}.png' -f $Label, $n)) | Out-Null
        }
    }
    Start-Sleep -Seconds 1
    $dir = $script:EvidenceDir
    if ($Extra) { $dir = $script:ExtraDir }
    Save-EvidenceConsole "auditlab-show-$Label" (Join-Path $dir "$Label.png")
    $log = Join-Path $script:EvidenceDir "$Label.txt"
    if (Test-Path -LiteralPath $log) {
        [IO.File]::ReadAllText($log)
        if ($Extra) { Move-Item -LiteralPath $log -Destination (Join-Path $script:ExtraDir "$Label.txt") }
    } else { "no log for $Label" }
    Close-EvidenceConsole 'run-show.cmd'
    Start-Sleep -Seconds 1
}
