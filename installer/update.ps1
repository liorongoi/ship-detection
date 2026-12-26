# Installs an older version with its choices, then the new one over it while the older one is open and
# at work, and looks at what is left.
param([Parameter(Mandatory)][string]$Old, [Parameter(Mandatory)][string]$New, [string]$Tasks = "airgapped")
$ErrorActionPreference = "Stop"
$Old, $New = (Resolve-Path $Old).Path, (Resolve-Path $New).Path

function Install([string]$Folder, [string[]]$More) {
    $setup = Get-ChildItem "$Folder\*.exe" | Select-Object -First 1
    $log = "$Folder\install.log"
    $done = Start-Process $setup.FullName -ArgumentList (@("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$log") + $More) -Wait -PassThru
    if ($done.ExitCode) { Get-Content $log -Tail 30; throw "Installing $($setup.Name) ended with code $($done.ExitCode)" }
}

$chat = $Tasks -match "chat"
$models = (Get-Content "$PSScriptRoot\chat.json" -Raw | ConvertFrom-Json).model.files.name
# Empty files in place of the language model: only whether an update keeps them matters here.
if ($chat) { $models | ForEach-Object { Set-Content "$Old\$_" "stands for the model" } }

# On the drive with room for the language model, for which the installer looks. The update has to find it.
Install $Old "/TASKS=$Tasks", "/DIR=`"$env:RUNNER_TEMP\Ship Finder`""
$links = [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop")
$before = $links | ForEach-Object { Get-ChildItem "$_\*.lnk" } | Where-Object Name -Match "Ship Finder|Navalytics"
$shell = New-Object -ComObject WScript.Shell
$place = $shell.CreateShortcut(($before | Where-Object Name -NotMatch "guide")[0].FullName).WorkingDirectory
$library = "$env:RUNNER_TEMP\library"
python "$PSScriptRoot\update.py" $place $library first
if ($LASTEXITCODE) { throw "The older version did not start" }

$open = @(Get-Process | Where-Object Path -Like "$place\*")
if (-not $open) { throw "The older version should still be open" }
$open | Format-Table Id, Path
$started = Get-Date
Install $New
Write-Output "Installed over the open app in $([int]((Get-Date) - $started).TotalSeconds) s"
if (Get-Process -Id $open.Id -ErrorAction SilentlyContinue | Where-Object Path -Like "$place\*") { throw "The older version is still open" }
# An app that closes by itself takes this file away. One that was ended leaves it.
if (Get-ChildItem "$env:LOCALAPPDATA\ShipDetection\sessions\*.json" -ErrorAction SilentlyContinue) { throw "The older version was ended, and could not save its job" }
$after = $links | ForEach-Object { Get-ChildItem "$_\*.lnk" } | Where-Object Name -Match "Ship Finder|Navalytics"
$after | Format-Table FullName
if ($after | Where-Object Name -Match "Ship Finder") { throw "An icon with the old name is left" }
if ($after.Count -ne 3) { throw "There should be 3 icons" }
foreach ($link in $after | Where-Object Name -NotMatch "guide") {
    $icon = $shell.CreateShortcut($link.FullName)
    Write-Output "$($icon.TargetPath) $($icon.Arguments)"
    if ($icon.WorkingDirectory -ne $place) { throw "It moved from $place to $($icon.WorkingDirectory)" }
    if (($icon.Arguments -match "--air-gapped") -ne ($Tasks -match "airgapped")) { throw "The update forgot the choice about the internet" }
    if (($icon.Arguments -match "--chat") -ne $chat) { throw "The update forgot the choice about the assistant" }
}
if ($chat) { $models | ForEach-Object { if (-not (Test-Path "$place\chat\$_")) { throw "The update lost the language model" } } }
python "$PSScriptRoot\update.py" $place $library again
if ($LASTEXITCODE) { throw "The new version does not show the old library" }
$entries = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" | Where-Object DisplayName -Match "Ship Finder|Navalytics"
$entries | Format-Table DisplayName, DisplayVersion
if (@($entries).Count -ne 1) { throw "Windows lists the app more than once" }
Write-Output "Updated"
