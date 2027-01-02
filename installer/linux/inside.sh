#!/usr/bin/env bash
# Runs in the container that try.sh starts: an ordinary user, no network, nothing but the package.
set -euo pipefail
folder=$HOME/plus
control=$folder/navalytics-plus
python() { "$folder/app/current/python/bin/python3" -I "$@"; }
expect() { # WORDS COMMAND ...: it must fail, and say this
    local words=$1 said
    shift
    if said=$("$@" 2>&1); then echo "It should have failed: $*" && exit 1; fi
    [[ $said == *"$words"* ]] || { echo "Not the expected words from $*: $said" && exit 1; }
}
copy_of_the_package() { # FOLDER: made of links, to change a file in it
    mkdir "$1" && ln -s /package/* "$1"
}

echo "-- precheck"
touch "$HOME/start"
expect "no NVIDIA driver" bash /package/precheck.sh
expect "from 1024 to 65535" bash /package/precheck.sh --port 80
mkdir "$HOME/bin"
fake() { # DRIVER
    printf '#!/bin/sh\ncase "$*" in *query*) echo "0, NVIDIA L40S, %s, 46068, 600, [N/A]";; esac\n' "$1" > "$HOME/bin/nvidia-smi"
    chmod 700 "$HOME/bin/nvidia-smi"
}
fake 515.65.01
expect "needs 525.60.13" env "PATH=$HOME/bin:$PATH" bash /package/precheck.sh
fake 570.133.20
PATH=$HOME/bin:$PATH bash /package/precheck.sh --folder "$folder"
expect "There is no card 3" env "PATH=$HOME/bin:$PATH" bash /package/precheck.sh --card 3
expect "may not write" bash /package/precheck.sh --without-gpu --folder /usr/navalytics
expect "holds other files" bash /package/precheck.sh --without-gpu --folder "$HOME"

echo "-- a changed package"
copy_of_the_package "$HOME/changed"
rm "$HOME/changed/uninstall.sh"
{ cat /package/uninstall.sh && echo "# changed"; } > "$HOME/changed/uninstall.sh"
expect "damaged or was changed" bash "$HOME/changed/install.sh" --without-gpu --folder "$folder"
[[ ! -e $folder ]]

echo "-- install"
bash /package/install.sh --without-gpu --folder "$folder" --name ships --images /try/images | tee "$HOME/said"
link=$(grep -o 'https://.*#key=.*' "$HOME/said")
grep -q "does NOT start by itself" "$HOME/said" # there is neither systemd nor cron in here
certificate=$folder/data/certificate/certificate.pem
[[ $(stat -c %a "$folder") == 700 && $(stat -c %a "$folder/data") == 700 ]]
python -c '
import sys
from pathlib import Path
open_to_others = [one for one in Path(sys.argv[1]).rglob("*") if one.is_file() and one.stat().st_mode & 0o077]
assert not open_to_others, open_to_others' "$folder/data"
# An algorithm is added as anyone would add one. The made-up image holds no real ship.
cp -a "$folder/app/current/examples/bright-spots" "$folder/app/current/plugins/"
"$control" restart
python /try/use.py first "$link" "$certificate"
# The program of the chat assistant finds all it needs but the library of the NVIDIA driver.
chat=$folder/app/current/chat/llama
beside=$(printf '%s:' "$folder"/app/current/python/lib/python3.12/site-packages/nvidia/*/lib)
LD_LIBRARY_PATH=$beside "$chat/llama-server" --version
missing=$(LD_LIBRARY_PATH=$beside ldd "$chat/libggml-cuda.so" | grep "not found")
[[ $missing == *"libcuda.so.1 => not found" && $missing != *$'\n'* ]] || { echo "Missing: $missing" && exit 1; }
"$control" status
[[ $("$control" start) == "It runs already."* ]]

echo "-- the server dies, and is started again"
number=
for one in /proc/[0-9]*; do
    [[ $(tr '\0' ' ' 2> /dev/null < "$one/cmdline") != *"visint_service.server "*" run " ]] || number=${one#/proc/}
done
kill -KILL "$number"
for ((left = 60; left > 0; left--)); do ! "$control" status > /dev/null || break; sleep 1; done
"$control" status

echo "-- an update that does not succeed"
expect "version before is started again" bash /package/install.sh --without-gpu --folder "$folder" --images "$folder/data"
python /try/use.py again "$link" "$certificate"

echo "-- an update"
bash /package/install.sh --without-gpu --folder "$folder" > "$HOME/said"
[[ $(< "$HOME/said") != *"#key="* ]] # the links of before still count
python /try/use.py again "$link" "$certificate"

echo "-- nothing was written anywhere else"
python -c '
import os, sys
from pathlib import Path
start, *ours = map(Path, sys.argv[1:])
for top, folders, files in os.walk("/"):
    here = Path(top)
    folders[:] = [f for f in folders if here / f not in (*ours, Path("/proc"), Path("/sys"), Path("/dev"))]
    for one in (here / f for f in files):
        about = one.lstat()
        if about.st_uid == os.getuid() and about.st_mtime > start.stat().st_mtime and one not in ours:
            sys.exit(f"Written: {one}")
' "$HOME/start" "$folder" "$HOME/bin" "$HOME/changed" "$HOME/said"

echo "-- uninstall"
expect "Nothing was removed" bash "$folder/uninstall.sh" < /dev/null
bash "$folder/uninstall.sh" --yes
[[ -f $folder/data/people.db && ! -e $folder/app && ! -e $control ]]
bash /package/uninstall.sh --folder "$folder" --with-data --yes
[[ ! -e $folder ]]
! grep -qs visint_service /proc/[0-9]*/cmdline || { echo "Something still runs" && exit 1; }
