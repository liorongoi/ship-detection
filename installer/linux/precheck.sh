#!/usr/bin/env bash
# Tells whether this server can run the app. Changes nothing, needs no network and no sudo.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=installer/linux/common.sh
source "$here/common.sh"

help() {
    say "bash precheck.sh [OPTIONS]    tells whether this server can run the app, and changes nothing"
    say "Give it the options that you will give to install.sh.$OPTIONS"
}
options "$@"

faults=0 warnings=0
ok() { say "  ok       $*"; }
warn() {
    say "  WARNING  $*"
    warnings=$((warnings + 1))
}
fail() {
    say "  FAILED   $*"
    faults=$((faults + 1))
}
at_least() { [[ $(printf '%s\n' "$1" "$2" | sort -V | head -n 1) == "$1" ]]; } # LEAST FOUND
gib() { say "$(($1 >> 30)) GB"; }
runs() { grep -qx "$1" /proc/[0-9]*/comm 2> /dev/null; }

say "Navalytics Plus $(about version) on $(uname -n)"
say
say "System"

if [[ $(uname -s) == Linux && $(uname -m) == x86_64 ]]; then
    ok "Linux on a 64-bit Intel or AMD processor"
else
    fail "This is $(uname -s) on $(uname -m). The app needs Linux on x86_64."
fi
system=$(sed -n 's/^PRETTY_NAME="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' /etc/os-release 2> /dev/null || true)
glibc=$(getconf GNU_LIBC_VERSION 2> /dev/null | sed 's/.* //' || true)
if [[ -n $glibc ]] && at_least 2.28 "$glibc"; then
    ok "${system:-This system} with glibc $glibc"
else
    fail "${system:-This system} has glibc ${glibc:-of another kind}. The app needs 2.28 or newer: RHEL or Rocky 8, Ubuntu 20.04, Debian 10, or later."
fi
if ((EUID == 0)); then
    fail "You are root. Install as the ordinary user that shall run the app. It needs no more rights."
else
    ok "Ordinary user $(id -un), no administrator rights needed"
fi
missing=()
for one in tar gzip sha256sum flock setsid realpath awk df stat find mktemp grep sed sort; do
    has "$one" || missing+=("$one")
done
if ((${#missing[@]})); then
    fail "These ordinary programs are missing: ${missing[*]}"
else
    ok "All ordinary programs that the scripts use are there"
fi
if grep -qw sse4_2 /proc/cpuinfo && grep -qw popcnt /proc/cpuinfo; then
    if grep -qw avx2 /proc/cpuinfo; then
        ok "$(nproc) processor cores"
    else
        warn "The processor has no AVX2, which the chat assistant needs."
    fi
else
    fail "The processor is too old: it has no SSE 4.2."
fi
memory=$(($(awk '$1 == "MemTotal:" {print $2}' /proc/meminfo) << 10))
if ((memory < 7 << 30)); then
    fail "$(gib "$memory") of memory. The app needs at least 8 GB."
elif ((memory < 30 << 30)); then
    warn "$(gib "$memory") of memory. 32 GB or more is better for large images and the chat assistant."
else
    ok "$(gib "$memory") of memory"
fi

say
say "The package"

complete=yes
for one in app.tar.gz package.txt checksums.txt install.sh uninstall.sh common.sh; do
    [[ -f $here/$one ]] || { complete=no && fail "$one is missing beside this script. Copy the whole folder again."; }
done
if [[ $complete == yes ]]; then
    if [[ $(stat -c %s "$here/app.tar.gz") == "$(about packed_bytes)" ]]; then
        ok "The package is complete. install.sh also compares its checksums."
    else
        fail "app.tar.gz was not copied completely. Copy it again."
    fi
    if [[ $chat == yes ]] && ! have_models; then
        chat=no
        warn "The files of the language model do not lie beside the installer, so there will be no chat assistant: $(models | tr '\n' ' ')"
    fi
fi

say
say "The folder $folder"

parent=$folder
while [[ ! -e $parent ]]; do parent=$(dirname "$parent"); done
if [[ -e $folder && ! -d $folder ]]; then
    fail "It is a file."
elif [[ ! -w $parent || ! -x $parent ]]; then
    fail "You may not write in $parent. Choose another place with --folder."
elif [[ -d $folder && ! -e $folder/$MARK && -n $(ls -A "$folder") ]]; then
    fail "It holds other files. Choose an empty or a new folder with --folder."
else
    if [[ -e $folder/$MARK ]]; then
        if [[ -O $folder/$MARK ]]; then
            ok "The app is installed here and will be updated. The data stay."
        else
            fail "It is the installation of $(stat -c %U "$folder/$MARK")."
        fi
    else
        ok "It can be written"
    fi
    probe=$(mktemp "$parent/.navalytics-probe.XXXXXX")
    trap 'rm -f "$probe"' EXIT
    printf '#!/bin/sh\nexit 0\n' > "$probe"
    chmod 700 "$probe"
    if "$probe" 2> /dev/null; then
        ok "Programs may run from it"
    else
        fail "The system allows no programs there (noexec). Choose another place with --folder."
    fi
    kind=$(stat -f -c %T "$parent")
    case $kind in
    nfs* | smb* | cifs | fuseblk | afs | lustre | gpfs | ceph)
        warn "It is on a network or shared disk ($kind). The libraries are safer and faster on a disk of this server." ;;
    esac
    if [[ $complete == yes ]]; then
        need=$(about unpacked_bytes)
        if [[ $chat == yes ]]; then
            while read -r one; do
                [[ -f $folder/models/$one ]] || need=$((need + $(stat -c %s "$here/$one")))
            done < <(models)
        fi
        free=$(df -P -B1 "$parent" | awk 'NR == 2 {print $4}')
        if ((free < need + (5 << 30))); then
            fail "$(gib "$free") are free. The app needs $(gib $((need + (5 << 30))))."
        elif ((free < need + (50 << 30))); then
            warn "$(gib "$free") are free. The app takes $(gib "$need"), which leaves little for pictures and imports."
        else
            ok "$(gib "$free") are free, and the app takes $(gib "$need")"
        fi
    fi
fi
for one in ${images[@]+"${images[@]}"}; do
    if [[ $one == /* && -d $one && -r $one && -x $one ]]; then
        ok "Images can be read from $one"
    else
        fail "Images: $one is not a folder that you can read. Give its whole path."
    fi
done

say
say "Graphics card"

if [[ $gpu == no ]]; then
    warn "Left out. The app works on the processor, which is many times slower."
elif ! has nvidia-smi; then
    fail "There is no NVIDIA driver (nvidia-smi is missing). Only an administrator can install it. To work without a card, add --without-gpu."
elif ! cards=$(nvidia-smi --query-gpu=index,name,driver_version,memory.total,memory.used,mig.mode.current \
    --format=csv,noheader,nounits 2>&1); then
    fail "The NVIDIA driver does not answer: ${cards%%$'\n'*}"
else
    used=no
    while IFS=, read -r index model driver total busy mig; do
        # csv puts a space before each value
        model=${model# } driver=${driver# } total=${total# } busy=${busy# } mig=${mig# }
        [[ $index == "${card:-0}" ]] || continue
        used=yes
        if at_least 525.60.13 "$driver"; then
            ok "Card $index: $model, driver $driver"
        else
            fail "Card $index: $model has driver $driver. The app needs 525.60.13 or newer."
        fi
        if [[ $total =~ ^[0-9]+$ ]]; then
            if ((total < 6000)); then
                fail "It has $total MiB of memory. The app needs at least 6 GB."
            elif [[ $chat == yes ]] && ((total < 15000)); then
                warn "It has $total MiB of memory, which is little for the chat assistant beside a search."
            else
                ok "It has $total MiB of memory"
            fi
            if [[ $busy =~ ^[0-9]+$ ]] && ((total - busy < 6000)); then
                warn "Other programs use $busy MiB of it now. The app needs about 6 GB for itself."
            fi
        fi
        [[ $mig != Enabled ]] ||
            warn "The card is divided (MIG). Give the UUID of one part, from nvidia-smi -L, with --card."
    done <<< "$cards"
    if [[ $card == MIG-* || $card == GPU-* ]]; then
        if [[ $(nvidia-smi -L) == *"$card"* ]]; then ok "The card $card is there"; else fail "There is no card $card."; fi
    elif [[ $used == no ]]; then
        fail "There is no card ${card:-0}. Found: $(nvidia-smi -L | tr '\n' ' ')"
    fi
    if [[ -e /dev/nvidiactl && ! -w /dev/nvidiactl ]]; then
        fail "You may not use the card (/dev/nvidiactl). An administrator must allow it, often with the group video or render."
    fi
fi

say
say "Network and start"

ours=no
if [[ -f $folder/data/server.json ]]; then
    before=$(sed -n 's/^ *"port": \([0-9]*\).*/\1/p' "$folder/data/server.json")
    [[ -n $port && $port != "$before" ]] || { port=$before && ours=yes; }
fi
port=${port:-8443}
if cat /proc/net/tcp /proc/net/tcp6 2> /dev/null |
    awk -v port="$(printf '%04X' "$port")" '$4 == "0A" && $2 ~ ":" port "$" {found = 1} END {exit !found}'; then
    if [[ $ours == yes ]]; then
        ok "Port $port, which the installed app uses now"
    else
        fail "Another program uses port $port. Choose another one with --port."
    fi
else
    ok "Port $port is free"
fi
if runs firewalld || grep -qsi '^ENABLED=yes' /etc/ufw/ufw.conf || runs nftables; then
    warn "This server has a firewall. If others cannot open the app, an administrator must allow TCP port $port."
fi
! runs fapolicyd ||
    warn "This server allows only approved programs (fapolicyd). An administrator must allow $folder."
if with_systemd && { stays || has loginctl; }; then
    ok "systemd can start the app with the server. install.sh asks it to, without sudo."
elif crontab_now > /dev/null; then
    ok "The crontab of $(id -un) can start the app with the server"
else
    warn "Neither systemd nor a crontab can be used. After a restart of the server, start the app yourself: $folder/$NAME start"
fi

say
if ((faults)); then
    say "This server is not ready: $faults failed, $warnings warnings."
    exit 1
fi
say "This server is ready. $warnings warnings."
