#!/bin/sh
# A stand-in for `ams-kernel build-tables`, which `tests/support/table_build.rs` copies beside the files it serves: it reads every input it is given, puts each table's settlement and join tables in place and writes its window payload from those files, and answers as the kernel does. Asked for the derived spec instead, it answers with the file `derived`. A file `at.<point>` beside it is run at that point, in this shell, for a kernel that goes wrong there.
here=$(dirname "$0")
at() { if [ -f "$here/at.$1" ]; then . "$here/at.$1"; fi; }
if [ "$1" = derive-spec ]; then
    at derive
    cat "$2" >"$here/spec.derived"
    cat "$here/derived"
    exit 0
fi
echo $$ >"$here/pid"
printf '%s\n' "$@" >"$here/arguments"
printf '%s\n' "MallocLargeCache=$MallocLargeCache" >"$here/environment"
out=$3
at start
cat "$2" >"$here/spec.seen"
rm -f "$here"/previous.*
for argument; do
    case $argument in
    --previous=*)
        rest=${argument#--previous=}
        config=${rest%%=*}
        for part in $(echo "${rest#*=}" | tr , ' '); do
            cat "${part%:*}" >>"$here/previous.$config"
        done
        ;;
    esac
done
at payloads
for argument; do
    case $argument in
    --windows=*)
        rest=${argument#--windows=}
        config=${rest%%=*}
        payload=$here/$config.base
        if [ -f "$here/previous.$config" ]; then payload=$here/$config.segment; fi
        cp "$here/$config.settlement" "$out/settlement-$config.tsv.partial"
        mv -f "$out/settlement-$config.tsv.partial" "$out/settlement-$config.tsv"
        cp "$here/$config.joins" "$out/joins-$config.tsv.partial"
        mv -f "$out/joins-$config.tsv.partial" "$out/joins-$config.tsv"
        cat "$payload" >"${rest#*=}"
        bytes=$(($(wc -c <"$payload")))
        printf '{"config":"%s","digest":"%s","windows_bytes":%s}\n' "$config" "$(cat "$here/$config.digest")" "$bytes" >>"$here/answer.new"
        ;;
    esac
done
at answer
echo "[t] stand_in 0.0s" >&2
cat "$here/answer.new"
rm -f "$here/answer.new"
at end
exit 0
