$ErrorActionPreference = "Stop"

$py = (Get-Command python.exe).Source
$script = Join-Path $PSScriptRoot "miyoo_send.py"
$configPath = Join-Path $PSScriptRoot "config.json"
$examplePath = Join-Path $PSScriptRoot "config.example.json"

if (-not (Test-Path $configPath) -and (Test-Path $examplePath)) {
    Copy-Item $examplePath $configPath
    Write-Host "Created config.json from config.example.json"
}

$cfg = Get-Content $configPath -Raw | ConvertFrom-Json
$sendTo = [Environment]::GetFolderPath("SendTo")
$shell = New-Object -ComObject WScript.Shell

if ($cfg.devices) {
    $deviceNames = @($cfg.devices.PSObject.Properties | ForEach-Object { $_.Name })
} else {
    $deviceNames = @("Miyoo")
}

foreach ($name in $deviceNames) {
    $lnk = Join-Path $sendTo "$name.lnk"
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $py
    $s.Arguments = "`"$script`" --device `"$name`""
    $s.WorkingDirectory = $PSScriptRoot
    $s.IconLocation = "shell32.dll,43"
    $s.Save()
    Write-Host "Installed: $lnk"
}

if ($deviceNames.Count -gt 1) {
    $allLnk = Join-Path $sendTo "All Retro Devices.lnk"
    $s = $shell.CreateShortcut($allLnk)
    $s.TargetPath = $py
    $s.Arguments = "`"$script`" --device all"
    $s.WorkingDirectory = $PSScriptRoot
    $s.IconLocation = "shell32.dll,43"
    $s.Save()
    Write-Host "Installed: $allLnk"
}
