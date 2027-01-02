#!/usr/bin/env bash
# Builds the offline package for Linux servers. Needs the internet, uv, Node.js and 40 GB of disk.
#
#   bash installer/linux/build.sh AREA OUTPUT [NATIVE]
#
# First get the models of the ship plug-in: python tools/get_models.py
# NATIVE is a folder that native.sh made before. Without it, that is done now, which takes about
# an hour. PLUGINS names another folder of algorithms than `plugins` in this repository.
set -euo pipefail

linux=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
installer=$(dirname "$linux")
repository=$(dirname "$installer")
area=$(realpath -- "$1")
output=$(realpath -m -- "$2")
native=${3:-$output/native}
plugins=$(realpath -- "${PLUGINS:-$repository/plugins}")
app=$output/app

[[ ! -e $output ]] || { echo "$output already exists. Choose a new folder." >&2 && exit 1; }
mkdir -p "$app/server"

[[ -n ${3:-} ]] || bash "$linux/native.sh" "$native"
(cd "$repository/interface" && npm ci --no-audit --no-fund && npm run build)

# A Python that can be moved to any folder, unlike an installed one or a venv.
uv python install 3.12 --install-dir "$output/download" --no-bin
mv "$(realpath "$output/download/cpython-3.12-linux-x86_64-gnu")" "$app/python"
rm -rf -- "${output:?}/download"
python=$app/python/bin/python3

# Fixed versions, each checked against its hash. PyPI's PyTorch 2.9.1 for Linux is the one with
# CUDA 12.8, which accepts drivers from 525 on. To take newer versions, run in the repository:
#   uv pip compile pyproject.toml --python-platform x86_64-manylinux_2_28 --python-version 3.12
#     --generate-hashes --no-emit-package openvino-telemetry --constraint installer/linux/pins.txt
#     --upgrade -o installer/linux/requirements.txt
pip=(uv pip install --python "$python" --break-system-packages --link-mode copy --no-deps)
# Named, because this computer may be newer than the servers, and would take libraries for itself.
"${pip[@]}" --python-platform x86_64-manylinux_2_28 --only-binary :all: --require-hashes -r "$linux/requirements.txt"
"${pip[@]}" --no-build-isolation "$repository"
site=$app/python/lib/python3.12/site-packages
cp "$native/lib/libexpat.so.1" "$site/rasterio.libs"
# Only needed to compile programs, or for other uses of Python.
rm -rf -- "${site:?}/torch/include" "${site:?}/torch/test" "${app:?}/python/include"
find "$app/python/lib" -name '*.a' -delete

cp -R "$plugins" "$app/plugins"
cp -R "$repository/examples" "$app/examples"
cp -R "$area" "$app/area"
find "$app/plugins" "$app/examples" -depth -type d -name __pycache__ -exec rm -r {} +
"$python" -I "$installer/guide.py" "$repository/interface/public/guide" "$app/plugins" "$app/guide"
"$python" -I "$installer/check.py" "$app/plugins" "$app/area"
"$python" -I "$installer/check.py" "$app/examples"
cp "$repository/docs/plugins.md" "$app/examples/README.md"
cp "$repository/NOTICE" "$app"
mkdir "$app/chat"
cp -a "$native/llama" "$app/chat/llama"
"$python" -I "$installer/components.py" "$app/components.txt"

cp "$linux"/{common.sh,uninstall.sh,navalytics-plus} "$app/server"
chmod 755 "$app/server/navalytics-plus" "$app/server/uninstall.sh"

# Proves that the pieces fit together before they are packed.
"$python" -I -c 'import openvino, torch, torchvision, visint_service.server, visint_worker.job
from pathlib import Path
assert torch.version.cuda == "12.8"
assert (Path(visint_service.server.__file__).parent / "interface/index.html").is_file()'
# Compiled now, because nothing is written into the installed program.
"$python" -I -m compileall -q -j 0 -x "/(test|tests|lib2to3)/" "$app/python/lib" "$app/plugins"
chmod -R u+w,go-w,a+rX "$app"

version=$("$python" -I -c 'from importlib.metadata import version; print(version("navalytics-plus"))')
package=$output/navalytics-plus-$version-linux
mkdir "$package"
pack=gzip
! command -v pigz > /dev/null || pack=pigz
tar -C "$app" --owner=0 --group=0 --sort=name -cf - . | "$pack" -6 > "$package/app.tar.gz"
{
    echo "version=$version"
    echo "packed_bytes=$(stat -c %s "$package/app.tar.gz")"
    echo "unpacked_bytes=$(($(du -s --block-size=1 "$app" | cut -f 1)))"
} > "$package/package.txt"
cp "$linux"/{precheck,install,uninstall,common}.sh "$linux/README.txt" "$package"
chmod 755 "$package"/{precheck,install,uninstall}.sh
cp "$app/components.txt" "$package"

# So that the copy can be checked after it was carried to the server (INS-5).
(cd "$package" && sha256sum -- *.sh *.txt app.tar.gz > checksums.new && mv checksums.new checksums.txt)
"$python" -I - "$installer/chat.json" >> "$package/checksums.txt" << 'END'
import json, sys
for file in json.load(open(sys.argv[1]))["model"]["files"]:
    print(f"{file['sha256']}  {file['name']}")
END
echo "The package is ready in $package"
