#!/bin/sh
# A stand-in for the kernel's checks of a build's tables (`replay-strings`, `witness-rules`, `replay-emitted`) and for `ligature-outgoing`, which the tests copy beside what it answers: it notes its process and its arguments, keeps every input it is given, and answers with the file `answer.<name>`, where <name> is the verb, with the configuration after it for a walk of the shipped order and `every-set` for a replay held to that table. Where a file `holds` is beside it, it refuses a settlement table of another hash than it is told, as the kernel always does. A file `at.<name>` beside it is run before the answer, in this shell, for a kernel that goes wrong there.
here=${0%/*}
name=$1
for argument; do
    case $argument in
    --config=*) name=$1.${argument#--config=} ;;
    --rules=*) name=$1.${argument#--rules=} ;;
    esac
done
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
    -) cat >"$here/seen.$name.stdin" ;;
    --table=*) tables=${argument#--table=} && tables=${tables%/*} ;;
    --settlement-sha256=*)
        if [ -f "$here/holds" ]; then
            rest=${argument#--settlement-sha256=}
            table=${tables:-$3}/settlement-${rest%%=*}.tsv
            sum=$(hash <"$table")
            if [ "${sum%% *}" != "${rest#*=}" ]; then
                echo "ams-kernel: $table: it is not the table the caller means" >&2
                exit 1
            fi
        fi
        ;;
    --certificates=*) rest=${argument#--certificates=} && keep "certificates.${rest%%=*}" "${rest#*=}" ;;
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
