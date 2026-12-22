#!/bin/sh
# A stand-in for the kernel's checks of a build's tables (`replay-strings`, `witness-rules`, `replay-emitted`) and for `ligature-outgoing`, which `tests/table_gates.rs` copies beside what it answers: it notes its process and its arguments, keeps every input it is given, and answers with the file `answer.<name>`, where <name> is the verb, with the configuration after it for a walk of the shipped order. A file `at.<name>` beside it is run before the answer, in this shell, for a kernel that goes wrong there.
here=$(dirname "$0")
name=$1
for argument; do
    case $argument in --config=*) name=$1.${argument#--config=} ;; esac
done
echo $$ >>"$here/pids"
echo "$name" >>"$here/started"
printf '%s\n' "$@" >"$here/arguments.$name"
printf '%s\n' "MallocLargeCache=$MallocLargeCache" >"$here/environment.$name"
keep() { cat "$2" >"$here/seen.$name.$1"; }
for argument; do
    case $argument in
    /dev/fd/*) keep spec "$argument" ;;
    -) cat >"$here/seen.$name.stdin" ;;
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
