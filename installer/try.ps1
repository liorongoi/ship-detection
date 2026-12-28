# Installs the built installer, uses the installed copy without a network, and removes it.
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = "Stop"

$setup = Get-ChildItem "$Folder\visint-baseline-*.exe" | Select-Object -First 1
# People have names with letters outside English, and folders with spaces.
# The drive of the runner's own folder has more room than C: does.
$place = "$(if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:USERPROFILE })\Ünal אבג\VISINT Baseline"
# The standard installer has no such choice. The model lies beside the NVIDIA one.
$model = Get-ChildItem "$Folder\*.gguf"
$tasks = if ($model) { "chat" } else { "" }
$done = Start-Process $setup.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/MERGETASKS=$tasks", "/DIR=`"$place`"", "/LOG=$Folder\install.log" -Wait -PassThru
Get-PSDrive -PSProvider FileSystem | Format-Table Name, Used, Free
if ($done.ExitCode) { Get-Content "$Folder\install.log" -Tail 30; throw "Installing ended with code $($done.ExitCode)" }

foreach ($program in "python.exe", "pythonw.exe") {
    New-NetFirewallRule -DisplayName "VISINT Baseline offline $program" -Direction Outbound -Program "$place\python\$program" -Action Block | Out-Null
}
# Windows does not apply these rules to calls within the computer, which the app needs.
$reached = & "$place\python\python.exe" -I -c "import socket; print(socket.socket().connect_ex(('1.1.1.1', 443)))"
if ($model) {
    New-NetFirewallRule -DisplayName "VISINT Baseline offline chat" -Direction Outbound -Program "$place\chat\llama\llama-server.exe" -Action Block | Out-Null
    $model | Remove-Item # the runner has little room, and the installed copy is used
}
elseif (Test-Path "$place\chat") { throw "This version must not hold the chat assistant" }
if ($reached -eq "0") { throw "The app can still reach the internet, so this would prove nothing" }
python "$PSScriptRoot\try.py" $place
if ($LASTEXITCODE) { throw "The installed app did not pass" }

$gone = Start-Process "$place\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES" -Wait -PassThru
if ($gone.ExitCode) { throw "Removing ended with code $($gone.ExitCode)" }
Start-Sleep 5
if (Test-Path "$place\python\python.exe") { throw "Removing left the program behind" }
Write-Output "Installed, used and removed"
