# Shared by precheck.sh, install.sh, uninstall.sh and navalytics-plus. Needs bash, coreutils, sed,
# grep, tar and gzip, and nothing else. `here` is the folder of the script that reads this file.
# shellcheck shell=bash disable=SC2034,SC2154

NAME=navalytics-plus
MARK=.navalytics-plus # lies in every installed folder; nothing is removed from one without it
UNIT=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$NAME.service

say() { printf '%s\n' "$*"; }
stop_with() {
    printf '%s\n' "$*" >&2
    exit 1
}

# What install.sh and precheck.sh understand.
folder=$HOME/$NAME
port=
names=()
images=()
language=
administrator=$(id -un)
card=
gpu=yes
chat=yes
start=yes

options() {
    while (($#)); do
        case $1 in
        --without-gpu) gpu=no ;;
        --without-chat) chat=no ;;
        --no-start) start=no ;;
        -h | --help) help && exit 0 ;;
        --folder | --port | --name | --images | --language | --administrator | --card)
            (($# > 1)) || stop_with "$1 needs a value. See --help."
            case $1 in
            --folder) folder=$2 ;;
            --port) port=$2 ;;
            --name) names+=("$2") ;;
            --images) images+=("$2") ;;
            --language) language=$2 ;;
            --administrator) administrator=$2 ;;
            --card) card=$2 ;;
            esac
            shift
            ;;
        *) stop_with "$1 is not an option. See --help." ;;
        esac
        shift
    done
    # It becomes part of a systemd unit and a line of the crontab, where other characters mean more.
    [[ $folder == /* ]] || folder=$PWD/$folder
    [[ $folder =~ ^/[A-Za-z0-9._/@+-]+$ ]] ||
        stop_with "Choose a folder whose path has only letters, digits and . _ / @ + -"
    folder=$(realpath -m -- "$folder")
    [[ -z $port ]] || { [[ $port =~ ^[1-9][0-9]{3,4}$ ]] && ((port >= 1024 && port <= 65535)); } ||
        stop_with "The port is a number from 1024 to 65535."
}

OPTIONS="
  --folder FOLDER        where to install          (now $folder)
  --port PORT            where people reach it     (8443)
  --name NAME            how browsers reach this server: its name or address. Can be repeated.
                         (without it: what the server calls itself)
  --images FOLDER        people may choose images from here. Can be repeated.
  --administrator NAME   the first person who may use the app  ($administrator)
  --language en|he       of the page, until a person chooses   (en)
  --card NUMBER          the graphics card to use, as nvidia-smi numbers them  (the first)
  --without-gpu          work on the processor, which is many times slower
  --without-chat         leave out the chat assistant"

has() { command -v "$1" > /dev/null 2>&1; }

about() { sed -n "s/^$1=//p" "$here/package.txt"; } # one value of the package

models() { sed -n 's/^[0-9a-f]\{64\}  \(.*\.gguf\)$/\1/p' "$here/checksums.txt"; }

have_models() { # all files of the language model lie beside the installer
    local one
    while read -r one; do [[ -f $here/$one ]] || return 1; done < <(models)
}

# ---- systemd of this user, which needs no administrator ----

with_systemd() { # whether it can be used from here
    has systemctl || return 1
    [[ -n ${XDG_RUNTIME_DIR:-} || ! -d /run/user/$UID ]] || export XDG_RUNTIME_DIR=/run/user/$UID
    systemctl --user show-environment > /dev/null 2>&1
}

stays() { [[ $(loginctl show-user "$(id -un)" -p Linger 2> /dev/null) == Linger=yes ]]; }

# ---- the crontab of this user ----

crontab_now() { # prints it, or fails if it may not be used
    local said
    has crontab || return 1
    if said=$(crontab -l 2>&1); then
        printf '%s\n' "$said"
    else
        [[ $said == *"no crontab"* ]] # only then is it safe to write a new one
    fi
}

crontab_without_us() { # LINES: takes our line out
    local line
    while IFS= read -r line; do
        [[ $line == *"# $NAME $folder" ]] || printf '%s\n' "$line"
    done <<< "$1"
}

no_start_by_itself() { # takes our unit and our line in the crontab away
    local lines others
    if [[ -f $UNIT ]] && grep -qF "ExecStart=$folder/$NAME " "$UNIT"; then
        ! with_systemd || systemctl --user disable "$NAME" > /dev/null 2>&1 || true
        rm -f -- "${UNIT:?}"
        ! with_systemd || systemctl --user daemon-reload || true
    fi
    if lines=$(crontab_now); then
        others=$(crontab_without_us "$lines")
        [[ $others == "$lines" ]] || printf '%s\n' "$others" | crontab -
    fi
}

setting() { # NAME: what the installed app has for it, if it is a number or a word
    sed -n "s/^ *\"$1\": \"\{0,1\}\([^\",]*\)\"\{0,1\},\{0,1\}$/\1/p" "$folder/data/server.json" 2> /dev/null |
        grep -vx null || true
}
