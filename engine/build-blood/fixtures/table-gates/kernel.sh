#!/bin/sh
# A stand-in for the kernel's checks of a build's table (`replay-strings`, `witness-rules`, `replay-emitted`) and for `ligature-outgoing`, which the tests copy beside what it answers: it notes its process and its arguments, keeps every input it is given (of the table that `replay-emitted` reads from its stdin only the SHA-256, in `seen.replay-emitted.stdin.sha256` once the whole table is read), and answers with the file `answer.<verb>`. Where a file `holds` is beside it, it refuses a settlement table of another hash than it is told, as the kernel always does. A file `at.<verb>` beside it is run before the answer, in this shell, for a kernel that goes wrong there.
here=${0%/*}
# The first word is the program's name for the kernel's commands.
shift
name=$1
echo $$ >>"$here/pids"
echo "$name" >>"$here/started"
printf '%s\n' "$@" >"$here/arguments.$name"
printf '%s\n' "MallocLargeCache=$MallocLargeCache" >"$here/environment.$name"
# `shasum` is a script, which takes several times as long to start.
hash() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi; }
keep() { cat "$2" >"$here/seen.$name.$1"; }
for argument; do
    case $argument in
    /dev/fd/*) keep spec "$argument" ;;
    -)
        if [ "$name" = replay-emitted ]; then
            sum=$(hash) && echo "${sum%% *}" >"$here/seen.$name.stdin.partial" && mv -f "$here/seen.$name.stdin.partial" "$here/seen.$name.stdin.sha256"
        else
            cat >"$here/seen.$name.stdin"
        fi
        ;;
    --table=*) tables=${argument#--table=} && tables=${tables%/*} ;;
    --settlement-sha256=*)
        if [ -f "$here/holds" ]; then
            table=${tables:-$3}/settlement-every-set.tsv
            sum=$(hash <"$table")
            if [ "${sum%% *}" != "${argument#--settlement-sha256=}" ]; then
                echo "ams kernel: $table: it is not the table the caller means" >&2
                exit 1
            fi
        fi
        ;;
    --certificates=*) keep certificates "${argument#*=}" ;;
    --order=*) keep order "${argument#*=}" ;;
    --context=*) keep context "${argument#*=}" ;;
    --settle-answers=*) keep answers "${argument#*=}" ;;
    --segments=*)
        for part in $(echo "${argument#*=}" | tr , ' '); do keep "segment.${part#*:}" "${part%:*}"; done
        ;;
    esac
done
if [ -f "$here/at.$name" ]; then . "$here/at.$name"; fi
if [ "$1" != ligature-outgoing ]; then echo "[t] stand_in[$name] 0.0s" >&2; fi
cat "$here/answer.$name"
