# Packs the offline test kit: Python, PyTorch for NVIDIA cards, the models and the
# test images in one folder that runs without installing anything or a network.
#
# Needs internet access and uv (https://docs.astral.sh/uv/). Run from the repository:
#   powershell -File tools\test_kit\build.ps1 -Models D:\models -Output D:\ship-test-kit
param(
    [Parameter(Mandatory)][string]$Models,
    [Parameter(Mandatory)][string]$Output
)
$ErrorActionPreference = "Stop"
$repository = Resolve-Path "$PSScriptRoot\..\.."

# CUDA 12.8 is the one version that runs every card from the RTX 20 series to the newest
# and accepts drivers older than 580. PyTorch 2.9.1 is a release that offers it.
$torch = "torch==2.9.1+cu128", "torchvision==0.24.1+cu128"
$torchIndex = "https://download.pytorch.org/whl/cu128"

if (Test-Path $Output) { throw "$Output already exists. Choose a new folder." }
New-Item -ItemType Directory "$Output\models" | Out-Null

function Invoke-Checked {
    $command, $arguments = $args
    & $command @arguments
    if ($LASTEXITCODE) { throw "$command stopped with code $LASTEXITCODE" }
}

# A Python that can be moved to any folder, unlike an installed one or a venv.
Invoke-Checked uv python install 3.12 --install-dir "$Output\download" --no-bin --no-registry
Move-Item (Get-Item "$Output\download\cpython-3.12.*").FullName "$Output\python"
Remove-Item -Recurse -Force "$Output\download"
$python = "$Output\python\python.exe"

$pip = "pip", "install", "--python", $python, "--break-system-packages", "--link-mode", "copy"
Invoke-Checked uv @pip --index-url $torchIndex --no-deps @torch
# msvc-runtime brings the Microsoft libraries that a bare Windows may lack.
Invoke-Checked uv @pip msvc-runtime "$repository"

foreach ($pattern in "skylight-*.safetensors", "skylight-*-cpu.bin") {
    $files = Get-ChildItem -Path $Models -Filter $pattern
    if (-not $files) { throw "No $pattern in $Models" }
    $files | Copy-Item -Destination "$Output\models"
}
Copy-Item "$PSScriptRoot\samples\sample-*.npz" "$Output\models"
Copy-Item "$PSScriptRoot\run-test.cmd", "$PSScriptRoot\READ ME.txt" $Output
Copy-Item "$repository\NOTICE" $Output

# Proves that the pieces fit together before the kit is carried away.
Invoke-Checked $python -I -B -c "import openvino, torch, torchvision, rasterio, shipdet_worker.selftest; assert torch.backends.cuda.is_built()"
Write-Output "The kit is ready in $Output"
