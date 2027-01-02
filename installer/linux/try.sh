#!/usr/bin/env bash
# Tries the package as an ordinary user without sudo and without a network, in bare containers:
#
#   bash installer/linux/try.sh PACKAGE [IMAGE ...]
#
# PACKAGE is the folder that build.sh made. It installs, uses, updates, breaks and removes the app.
# Needs Docker, and the development tools in PYTHON. There is no graphics card in it: `precheck.sh`
# is tried with a made-up nvidia-smi, and the detection runs on the processor.
set -euo pipefail

linux=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
package=$(realpath -- "$1")
shift
(($#)) || set -- rockylinux:8 ubuntu:22.04
work=$(mktemp -d)
trap 'docker rm -f navalytics-try > /dev/null 2>&1 || true
docker volume rm -f navalytics-try > /dev/null 2>&1 || true
rm -rf -- "${work:?}"' EXIT

mkdir "$work/images"
(cd "$linux/../.." && "${PYTHON:-python3}" -c '
import sys
from pathlib import Path
from tests.conftest import large_sentinel2
large_sentinel2(Path(sys.argv[1]))' "$work/images")
cp "$linux"/{inside.sh,use.py} "$work"
echo "operator:x:1234:1234::/home/operator:/bin/bash" > "$work/passwd"
chmod -R a+rX "$work"

for image; do
    echo "==== $image"
    docker volume create navalytics-try > /dev/null
    docker run --rm --network none --volume navalytics-try:/home/operator "$image" \
        chown 1234:1234 /home/operator
    docker run --name navalytics-try --rm --init --network none --hostname ships \
        --add-host ships:127.0.0.1 \
        --user 1234:1234 --cap-drop ALL --security-opt no-new-privileges \
        --env HOME=/home/operator --volume navalytics-try:/home/operator \
        --volume "$work/passwd:/etc/passwd:ro" --volume "$work:/try:ro" \
        --volume "$package:/package:ro" "$image" bash /try/inside.sh
    docker volume rm navalytics-try > /dev/null
done
echo "The package passed"
