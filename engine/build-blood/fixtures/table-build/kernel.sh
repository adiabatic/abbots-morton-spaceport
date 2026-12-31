#!/bin/sh
# A stand-in for `ams kernel build-tables`, which the tests copy beside the files it serves: it reads every input it is given, puts the table's settlement and join tables in place and writes its window payload from those files, and answers as the kernel does. Asked for the derived spec instead, it answers with the file `derived`. A file `at.<point>` beside it is run at that point, in this shell, for a kernel that goes wrong there.
here=${0%/*}
# The first word is the program's name for the kernel's commands.
shift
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
table=every-set
at start
cat "$2" >"$here/spec.seen"
rm -f "$here"/previous.*
for argument; do
    case $argument in
    --previous=*)
        for part in $(echo "${argument#--previous=}" | tr , ' '); do
            cat "${part%:*}" >>"$here/previous.$table"
        done
        ;;
    esac
done
at payloads
for argument; do
    case $argument in
    --windows=*)
        payload=$here/$table.base
        if [ -f "$here/previous.$table" ]; then payload=$here/$table.segment; fi
        cp "$here/$table.settlement" "$out/settlement-$table.tsv.partial"
        mv -f "$out/settlement-$table.tsv.partial" "$out/settlement-$table.tsv"
        cp "$here/$table.joins" "$out/joins-$table.tsv.partial"
        mv -f "$out/joins-$table.tsv.partial" "$out/joins-$table.tsv"
        cat "$payload" >"${argument#--windows=}"
        bytes=$(($(wc -c <"$payload")))
        read -r digest <"$here/$table.digest"
        printf '{"digest":"%s","windows_bytes":%s}\n' "$digest" "$bytes" >>"$here/answer.new"
        ;;
    esac
done
at answer
echo "[t] stand_in 0.0s" >&2
cat "$here/answer.new"
rm -f "$here/answer.new"
at end
exit 0
