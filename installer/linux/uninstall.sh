#!/usr/bin/env bash
# Removes the installed app. The data stay, unless --with-data is given. Needs no sudo.
set -euo pipefail
here=$(cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")" && pwd)
# shellcheck source=installer/linux/common.sh
source "$here/common.sh"

# Started from the installed app, it means that one.
installed=$(dirname "$(dirname "$(dirname "$here")")")
[[ ! -e $installed/$MARK ]] || folder=$installed

help() {
    say "bash uninstall.sh [--folder FOLDER] [--with-data] [--yes]"
    say
    say "  --folder FOLDER   the installed app ($folder)"
    say "  --with-data       also removes all libraries, people, settings and the change log"
    say "  --yes             does not ask"
}
with_data=no sure=no
while (($#)); do
    case $1 in
    --folder)
        (($# > 1)) || stop_with "--folder needs a value."
        folder=$2
        shift
        ;;
    --with-data) with_data=yes ;;
    --yes) sure=yes ;;
    -h | --help) help && exit 0 ;;
    *) stop_with "$1 is not an option. See --help." ;;
    esac
    shift
done
folder=$(realpath -m -- "$folder")
((EUID != 0)) || stop_with "Run it as the user who installed it, not as root."
[[ -e $folder/$MARK ]] || stop_with "Navalytics Plus is not installed in $folder. Name its folder with --folder."
[[ -O $folder/$MARK ]] || stop_with "Only the user who installed it can remove it."

ask() { # WORD
    local word
    [[ $sure == yes ]] || { read -rp "Type $1 to go on: " word && [[ $word == "$1" ]]; } ||
        stop_with "Nothing was removed."
}
say "This removes Navalytics Plus from $folder."
if [[ $with_data == yes ]]; then
    say "It also removes ALL DATA there: every library, decision, person and setting. This cannot be undone."
    ask DELETE
else
    say "The data stay in $folder/data."
    ask yes
fi

cd /
[[ ! -x $folder/$NAME ]] || "$folder/$NAME" stop
if [[ -f $UNIT ]] && grep -qF "ExecStart=$folder/" "$UNIT"; then
    ! with_systemd || systemctl --user disable "$NAME" > /dev/null 2>&1 || true
    rm -f -- "${UNIT:?}"
    ! with_systemd || systemctl --user daemon-reload || true
fi
if lines=$(crontab_now); then
    others=$(crontab_without_us "$lines")
    [[ $others == "$lines" ]] || printf '%s\n' "$others" | crontab -
fi

# Only what the installer made.
[[ ! -d $folder/app ]] || chmod -R u+w "$folder/app"
rm -rf -- "${folder:?}/app" "${folder:?}/models" "${folder:?}/before-update"
rm -f -- "${folder:?}/${NAME:?}" "${folder:?}/uninstall.sh"
if [[ $with_data == yes ]]; then
    rm -rf -- "${folder:?}/data"
    rm -f -- "${folder:?}/${MARK:?}"
    rmdir -- "$folder" 2> /dev/null || say "Other files are left in $folder."
    say "Navalytics Plus and its data are removed."
else
    say "Navalytics Plus is removed. To use the data again, install it in the same folder."
fi
