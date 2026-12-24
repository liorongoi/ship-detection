# Builds the Windows installer. Needs the internet, uv, Node.js and Inno Setup 6.
#
#   powershell -File installer\build.ps1 -Models D:\models -Area D:\area -Output D:\build
#
# -Gpu adds PyTorch for NVIDIA cards, about 3 GB more. Without it the app uses the
# processor and Intel graphics.
param(
    [Parameter(Mandatory)][string]$Models,
    [Parameter(Mandatory)][string]$Area,
    [Parameter(Mandatory)][string]$Output,
    [switch]$Gpu
)
$ErrorActionPreference = "Stop"
$repository = Resolve-Path "$PSScriptRoot\.."
$app = "$Output\app"

if ($Gpu) {
    # CUDA 12.8 is the one version that runs every card from the RTX 20 series to the newest
    # and accepts drivers older than 580. PyTorch 2.9.1 is a release that offers it.
    $torch = "torch==2.9.1+cu128", "torchvision==0.24.1+cu128"
    $torchIndex = "https://download.pytorch.org/whl/cu128"
} else {
    $torch = "torch==2.16.0", "torchvision==0.29.2"  # on Windows these are for the processor only
    $torchIndex = "https://pypi.org/simple"
}

if (Test-Path $app) { throw "$app already exists. Choose a new folder." }
New-Item -ItemType Directory "$app\models", "$app\area" | Out-Null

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
Invoke-Checked uv @pip --index-url $torchIndex --no-deps @torch
# msvc-runtime brings the Microsoft libraries that a bare Windows may lack.
Invoke-Checked uv @pip msvc-runtime
# Fixed versions, each checked against its hash. To take newer ones, run in the repository:
#   uv pip compile pyproject.toml --python-platform windows --python-version 3.12 --generate-hashes
#     --no-emit-package torch --no-emit-package torchvision --no-emit-package openvino-telemetry
#     --upgrade -o installer/requirements.txt
Invoke-Checked uv @pip --no-deps --require-hashes -r "$PSScriptRoot\requirements.txt"
Invoke-Checked uv @pip --no-deps "$repository"
# Only needed to compile programs against PyTorch.
Get-ChildItem "$app\python\Lib\site-packages\torch" -Recurse -Include *.lib, *.h, *.hpp | Remove-Item

foreach ($pattern in "skylight-*.safetensors", "skylight-*-cpu.bin") {
    $files = Get-ChildItem -Path $Models -Filter $pattern
    if (-not $files) { throw "No $pattern in $Models" }
    $files | Copy-Item -Destination "$app\models"
}
Copy-Item "$repository\tools\test_kit\samples\sample-*.npz" "$app\models"
Copy-Item "$Area\*" "$app\area" -Recurse
Copy-Item "$repository\interface\public\guide" $app -Recurse
Copy-Item "$repository\NOTICE", "$repository\installer\ship-finder.ico" $app

Invoke-Checked $python -I "$PSScriptRoot\components.py" "$app\components.txt"

# Proves that the pieces fit together before they are packed.
Invoke-Checked $python -I -c "import openvino, torch, torchvision, shipdet_service.main, shipdet_worker.job, tkinter; from pathlib import Path; assert (Path(shipdet_service.main.__file__).parent / 'interface/index.html').is_file()"

$version = & $python -I -c "from importlib.metadata import version; print(version('ship-detection'))"
$compiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
$kind = if ($Gpu) { "nvidia" } else { "standard" }
Invoke-Checked $compiler "/DVersion=$version" "/DKind=$kind" "/DApp=$app" "/O$Output" "$PSScriptRoot\ship-finder.iss"

# So that the copy can be checked after it was carried to another computer (INS-5).
Get-ChildItem $Output -File -Filter "ship-finder-*" | ForEach-Object {
    "$((Get-FileHash $_.FullName).Hash.ToLower())  $($_.Name)"
} | Set-Content "$Output\checksums.txt" -Encoding ascii
Write-Output "The installer is ready in $Output"
