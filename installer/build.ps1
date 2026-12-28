# Builds the Windows installer. Needs the internet, uv, Node.js and Inno Setup 6.
#
#   powershell -File installer\build.ps1 -Area D:\area -Output D:\build
#
# First get the models of the ship plug-in: python tools\get_models.py
# -Plugins names another folder of algorithms than `plugins` in this repository.
# -Gpu adds PyTorch for NVIDIA cards, about 3 GB more, and the program for the chat assistant.
# Without it the app uses the processor and Intel graphics.
param(
    [Parameter(Mandatory)][string]$Area,
    [Parameter(Mandatory)][string]$Output,
    [string]$Plugins = "$PSScriptRoot\..\plugins",
    [switch]$Gpu
)
$ErrorActionPreference = "Stop"
$repository = Resolve-Path "$PSScriptRoot\.."
$app = "$Output\app"
$kind = if ($Gpu) { "nvidia" } else { "standard" }

if (Test-Path $app) { throw "$app already exists. Choose a new folder." }
New-Item -ItemType Directory "$app\area" | Out-Null

function Invoke-Checked {
    $command, $arguments = $args
    & $command @arguments
    if ($LASTEXITCODE) { throw "$command stopped with code $LASTEXITCODE" }
}

Push-Location "$repository\interface"
Invoke-Checked npm ci --no-audit --no-fund
Invoke-Checked npm run build
Pop-Location

# A Python that can be moved to any folder, unlike an installed one or a venv.
Invoke-Checked uv python install 3.12 --install-dir "$Output\download" --no-bin --no-registry
Move-Item (Get-Item "$Output\download\cpython-3.12.*").FullName "$app\python"
$python = "$app\python\python.exe"

$pip = "pip", "install", "--python", $python, "--break-system-packages", "--link-mode", "copy"
# Both lists of packages are searched, which is safe because every file is checked.
Invoke-Checked uv @pip --extra-index-url https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match --no-deps --require-hashes -r "$PSScriptRoot\requirements-$kind.txt"
# Fixed versions, each checked against its hash. To take newer ones, run in the repository:
#   uv pip compile pyproject.toml --python-platform windows --python-version 3.12 --generate-hashes
#     --no-emit-package torch --no-emit-package torchvision --no-emit-package openvino-telemetry
#     --upgrade -o installer/requirements.txt
Invoke-Checked uv @pip --no-deps --require-hashes -r "$PSScriptRoot\requirements.txt"
Invoke-Checked uv @pip --no-deps --no-build-isolation "$repository"
# Only needed to compile programs against PyTorch.
Get-ChildItem "$app\python\Lib\site-packages\torch" -Recurse -Include *.lib, *.h, *.hpp | Remove-Item

Copy-Item $Plugins "$app\plugins" -Recurse
# To copy from, for whoever adds an algorithm. The app does not run them from here.
Copy-Item "$repository\examples" "$app\examples" -Recurse
Get-ChildItem "$app\plugins", "$app\examples" -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse
Copy-Item "$Area\*" "$app\area" -Recurse
Invoke-Checked $python -I "$PSScriptRoot\guide.py" "$repository\interface\public\guide" "$app\plugins" "$app\guide"
Invoke-Checked $python -I "$PSScriptRoot\check.py" "$app\plugins" "$app\area"
Invoke-Checked $python -I "$PSScriptRoot\check.py" "$app\examples"
Copy-Item "$repository\docs\plugins.md" "$app\examples\README.md"
Copy-Item "$repository\NOTICE", "$repository\installer\app.ico" $app

$chat = Get-Content "$PSScriptRoot\chat.json" | ConvertFrom-Json
if ($Gpu) {
    # The program that runs the language model. It uses the NVIDIA libraries that PyTorch brings,
    # so its own copies are left out. The model itself lies beside the installer (chat.json).
    $archive = "$Output\llama.zip"
    Invoke-WebRequest $chat.program.url -OutFile $archive
    $found = (Get-FileHash $archive).Hash.ToLower()
    if ($found -ne $chat.program.sha256) { throw "The program of the chat assistant has changed: $found" }
    Expand-Archive $archive "$app\chat\llama"
    Remove-Item $archive
    Copy-Item "$PSScriptRoot\llama-licence.txt" "$app\chat\llama"
    Invoke-Checked $python -I "$PSScriptRoot\trim_chat.py" "$app\chat\llama"
}

Invoke-Checked $python -I "$PSScriptRoot\components.py" "$app\components.txt"

# Proves that the pieces fit together before they are packed.
Invoke-Checked $python -I -c "import openvino, torch, torchvision, visint_service.main, visint_worker.job, tkinter; from pathlib import Path; assert (Path(visint_service.main.__file__).parent / 'interface/index.html').is_file()"

$version = & $python -I -c "from importlib.metadata import version; print(version('navalytics-plus'))"
$compiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
Invoke-Checked $compiler "/DVersion=$version" "/DKind=$kind" "/DApp=$app" "/DChatModel1=$($chat.model.files[0].name)" "/DChatModel2=$($chat.model.files[1].name)" "/O$Output" "$PSScriptRoot\app.iss"

# So that the copy can be checked after it was carried to another computer (INS-5).
Get-ChildItem $Output -File -Filter "navalytics-plus-*" | ForEach-Object {
    "$((Get-FileHash $_.FullName).Hash.ToLower())  $($_.Name)"
} | Set-Content "$Output\checksums.txt" -Encoding ascii
if ($Gpu) { $chat.model.files | ForEach-Object { "$($_.sha256)  $($_.name)" } | Add-Content "$Output\checksums.txt" -Encoding ascii }
Write-Output "The installer is ready in $Output"
