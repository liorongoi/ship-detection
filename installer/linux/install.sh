#!/usr/bin/env bash
# Installs or updates the app for several people. Needs no sudo, no password and no network.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=installer/linux/common.sh
source "$here/common.sh"
umask 077

help() {
    say "bash install.sh [OPTIONS]    installs the app, or updates it and keeps the data$OPTIONS"
    say "  --no-start             only install. Start it later with $NAME start."
}
options "$@"

bash "$here/precheck.sh" "$@" || stop_with "Nothing was installed."
[[ $chat == no ]] || have_models || chat=no

say
say "Comparing the checksums..."
# The large files of the language model may be left out on purpose.
(cd "$here" && { [[ $chat == yes ]] && cat checksums.txt || grep -v '\.gguf$' checksums.txt; } |
    sha256sum --check --quiet --strict) ||
    stop_with "A file is damaged or was changed. Copy the whole folder again. Nothing was installed."

mkdir -p "$folder"
chmod 700 "$folder"
: >> "$folder/$MARK"
exec 8< "$folder/$MARK"
flock -n 8 || stop_with "Another installation works in $folder."

app=$folder/app
data=$folder/data
saved=$folder/before-update
mkdir -p "$app" "$data" "$folder/models"
before=$(readlink "$app/current" 2> /dev/null || true)
new=$(about version)-$(date -u +%Y%m%d%H%M%S)
program=$app/$new
stopped=no switched=no finished=no

point_to() { # VERSION: in one step, so that there is always a whole one
    ln -sfn "$1" "$app/next"
    mv -Tf "$app/next" "$app/current"
}
remove_version() {
    [[ -n $1 && -d $app/$1 ]] || return 0
    chmod -R u+w "$app/$1"
    rm -rf -- "${app:?}/${1:?}"
}
records() { # COMMAND ...: does this with every database of the data, and the settings
    (
        cd "${data:?}"
        shopt -s globstar nullglob dotglob
        for one in ./**/*.db* ./server.json; do
            [[ ! -f $one || $one == ./exchange/* ]] || "$@" "$one"
        done
    )
}
undo() { # puts the version before back to work
    trap - EXIT
    [[ $finished == no ]] || exit 0
    say "The installation did not succeed." >&2
    if [[ $switched == yes ]]; then
        "$program/server/$NAME" stop > /dev/null 2>&1 || true
        if [[ -n $before ]]; then
            # The new version may have changed the form of the databases and the settings.
            records rm -f --
            cp -a "$saved/." "$data/"
            point_to "$before"
        else
            no_start_by_itself
            rm -f -- "${app:?}/current" "${folder:?}/${NAME:?}" "${folder:?}/uninstall.sh"
        fi
    fi
    remove_version "$new" || true
    if [[ $stopped == yes ]]; then
        say "The version before is started again." >&2
        "$app/$before/server/$NAME" start >&2 8<&- || true
    fi
    exit 1
}
trap undo EXIT
trap 'exit 1' INT TERM HUP

say "Unpacking..."
mkdir "$program"
tar -xzf "$here/app.tar.gz" -C "$program" --no-same-owner

if [[ $chat == yes ]]; then
    while read -r sum file; do
        kept=$folder/models/$file
        if ! { [[ -f $kept ]] && say "$sum  $kept" | sha256sum --check --status; }; then
            say "Copying $file..."
            cp --reflink=auto "$here/$file" "$kept.part"
            mv -f "$kept.part" "$kept"
        fi
    done < <(grep '\.gguf$' "$here/checksums.txt")
fi
while read -r file; do # they may also be there from an earlier installation
    [[ ! -f $folder/models/$file ]] || ln -s "../../../models/$file" "$program/chat/$file"
done < <(models)

if [[ -n $before && -d $app/$before/plugins ]]; then # algorithms that were added here
    for one in "$app/$before/plugins"/*/; do
        one=$(basename "$one")
        [[ ! -d $app/$before/plugins/$one || -e $program/plugins/$one ]] || cp -a "$app/$before/plugins/$one" "$program/plugins/"
    done
fi

inside() { env -u LD_LIBRARY_PATH -u LD_PRELOAD "$program/python/bin/python3" -I "$@" 8<&-; }
say "Trying the algorithms..."
if [[ $gpu == yes ]]; then
    tried=${card:-$(setting card)}
    [[ -z $tried ]] || export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=$tried
    inside -c '
import sys, torch
if not torch.cuda.is_available():
    sys.exit("PyTorch cannot use the graphics card. To work without it, add --without-gpu.")
field = torch.ones(1, 1, 64, 64, device="cuda")
torch.nn.functional.conv2d(field, field[..., :3, :3]).sum().item()
print("The app works with", torch.cuda.get_device_name())'
    inside -m visint_worker.cli selftest --plugins "$program/plugins"
else
    inside -m visint_worker.cli selftest --plugins "$program/plugins" --cpu
fi

if [[ -n $before ]]; then
    ! "$app/$before/server/$NAME" status > /dev/null 2>&1 || stopped=yes
    "$app/$before/server/$NAME" stop > /dev/null
    rm -rf -- "${folder:?}/before-update"
    mkdir "$saved"
    records cp -a --parents -t "$saved"
fi
switched=yes
point_to "$new"
ln -sfn "app/current/server/$NAME" "$folder/$NAME"
ln -sfn app/current/server/uninstall.sh "$folder/uninstall.sh"

settings=()
[[ -z $port ]] || settings+=(--port "$port")
[[ -z $language ]] || settings+=(--language "$language")
[[ -z $card ]] || settings+=(--card "$card")
((${#names[@]} == 0)) || settings+=(--names "${names[@]}")
((${#images[@]} == 0)) || settings+=(--images "${images[@]}")
"$folder/$NAME" set ${settings[@]+"${settings[@]}"} 8<&-

link=
if [[ -z $("$folder/$NAME" person list 8<&-) ]]; then
    link=$("$folder/$NAME" person add "$administrator" --administrator 8<&-)
fi

# Starts with the server: systemd if it lets this user stay without being signed in, or else cron.
starts=
if with_systemd && { [[ ! -f $UNIT ]] || grep -qF "ExecStart=$folder/$NAME " "$UNIT"; }; then
    stays || loginctl --no-ask-password enable-linger > /dev/null 2>&1 || true
    if stays; then
        mkdir -p "$(dirname "$UNIT")"
        # NoNewPrivileges would keep the NVIDIA driver from making its device files.
        cat > "$UNIT" << END
[Unit]
Description=Navalytics Plus
StartLimitIntervalSec=0

[Service]
ExecStart=$folder/$NAME run
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=default.target
END
        systemctl --user daemon-reload
        systemctl --user enable "$NAME" > /dev/null 2>&1
        starts=systemd
    fi
fi
if lines=$(crontab_now); then
    others=$(crontab_without_us "$lines")
    ours="@reboot $folder/$NAME start > /dev/null 2>&1 # $NAME $folder"
    if [[ $starts == systemd ]]; then
        [[ $others == "$lines" ]] || printf '%s\n' "$others" | crontab -
    elif printf '%s\n' ${others:+"$others"} "$ours" | crontab - 2> /dev/null; then
        starts=cron
    fi
fi

if [[ $start == yes ]]; then
    say "Starting..."
    "$folder/$NAME" start 8<&-
fi
finished=yes

for one in "$app"/*/; do # the one before stays, for whoever wants to look at it
    one=$(basename "$one")
    [[ $one == current || $one == "$new" || $one == "$before" ]] || remove_version "$one"
done

say
say "Navalytics Plus $(about version) is installed in $folder"
if [[ -z $starts ]]; then
    say "It does NOT start by itself after a restart of the server. Then run: $folder/$NAME start"
fi
if [[ -n $link ]]; then
    say
    say "The personal link of $administrator, who is the administrator. It is shown only now:"
    say
    say "    $link"
    say
    say "Keep it like a password. Add the others in the app under Settings, People, or with"
    say "    $folder/$NAME person add \"NAME\""
fi
say
say "Browsers warn once about the app's own certificate. Compare its fingerprint with:"
say "    $folder/$NAME show"
