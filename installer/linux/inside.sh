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
[[ -z $(find "$folder/data" -type f -perm /077) ]]
python /try/use.py first "$link" "$certificate"
timeout 20 env "LD_LIBRARY_PATH=$(printf '%s:' "$folder"/app/current/python/lib/python3.12/site-packages/nvidia/*/lib)" \
    "$folder/app/current/chat/llama/llama-server" --version
"$control" status
[[ $("$control" start) == "It runs already." ]]
cp -a "$folder/app/current/examples/bright-spots" "$folder/app/current/plugins/"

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
others=$(find / -xdev -newer "$HOME/start" -type f -user "$(id -un)" -not -path '/proc/*' 2> /dev/null || true)
others+=$(find "$HOME" -newer "$HOME/start" -type f -not -path "$folder/*" -not -path "$HOME/bin/*" \
    -not -path "$HOME/changed/*" -not -name said)
[[ -z $others ]] || { echo "Written: $others" && exit 1; }

echo "-- uninstall"
expect "Nothing was removed" bash "$folder/uninstall.sh" < /dev/null
bash "$folder/uninstall.sh" --yes
[[ -f $folder/data/people.db && ! -e $folder/app && ! -e $control ]]
bash /package/uninstall.sh --folder "$folder" --with-data --yes
[[ ! -e $folder ]]
! grep -qs visint_service /proc/[0-9]*/cmdline || { echo "Something still runs" && exit 1; }
