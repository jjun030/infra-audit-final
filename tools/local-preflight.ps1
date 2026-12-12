# PowerShell 5.1+ on Windows. Read-only checks; writes one JSON evidence file.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$evidenceDir = Join-Path $projectRoot 'evidence/local'
New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
$started = [DateTimeOffset]::UtcNow
$toolStatus = [ordered]@{}
foreach ($tool in @('terraform', 'ssh', 'tflint', 'trivy', 'checkov', 'k6')) {
    $toolStatus[$tool] = [bool](Get-Command $tool -CommandType Application -ErrorAction SilentlyContinue)
}
$tfVersion = $null
if ($toolStatus['terraform']) {
    $rawVersion = & terraform version -json 2>$null
    if ($LASTEXITCODE -eq 0) {
        $tfVersion = (($rawVersion -join " ") | ConvertFrom-Json).terraform_version
    }
}
$result = [ordered]@{
    stage = 'Windows preflight'
    started_utc = $started.ToString('o')
    powershell = $PSVersionTable.PSVersion.ToString()
    terraform_version = $tfVersion
    installed_tools = $toolStatus
    school_private_network = 'Not tested. Requires access to a designated course resource.'
    deployment = 'No resources changed.'
}
$file = Join-Path $evidenceDir ('00-preflight-' + $started.ToString('yyyyMMdd-HHmmss-fff') + '.json')
$json = $result | ConvertTo-Json -Depth 4
Set-Content -Path $file -Value $json -Encoding UTF8
Write-Output $json
