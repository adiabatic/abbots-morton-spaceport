#!/bin/sh
# Compiles `ams`, the program that the make targets and the Python tools run (`engine/ams-blood`), unless the one on disk is what the sources make. `make ams` runs this script, and so does `engine/tools/ams_program.py` before it starts the program; a call that finds nothing to do takes a fraction of a second.
#
#     engine/bootstrap.sh                 compiles `ams`
#     engine/bootstrap.sh blood ARGS...   runs `blood ARGS...` in the current folder as a compile here does, for the tests and the lint
#
# It needs Blood in the version that `package.lock` takes its packages from, and Clang 16 or later (on 64-bit Arm, Clang 18 or later, or Apple Clang 17 or later), the one `BLOOD_CC` names or else the one on the PATH that Blood takes. What else the machine lacks it takes from the network, by the hash a lock gives: the source of HarfBuzz, in the uharfbuzz release that `uv.lock` pins, so the program and the Python tools shape with one HarfBuzz, and the Blood packages. HarfBuzz is compiled once into a library, since Blood compiles a C++ source that a package names again in every build (`anomalyco/blood#9233`).
#
# The program itself says whether it is what the sources make, and puts itself in place with the record of what it was made from (`build-blood/program_record.blood`). All that a call makes before that is in a folder of its own in `blood-target`, so what a stopped one leaves is taken for nothing, and a later one deletes it.
set -eu
here=$PWD
CDPATH='' cd -- "$(dirname -- "$0")"
place=blood-target
program=$place/ams
work=$place/.new.$$
vendored=sweep-blood/harfbuzz

# Ends the script with the status `blood test` has when it ran no test.
fail() {
    echo "bootstrap.sh: $*" >&2
    exit 2
}

case "${1:-}" in
    "" | blood | harfbuzz) ;;
    *) fail "it takes no arguments, or \`blood\` and what to run it with" ;;
esac
pin=$(sed -n '/^name = "uharfbuzz"$/,/^$/s/^sdist = { url = "\([^"]*\)", hash = "sha256:\([0-9a-f]*\)".*/\2 \1/p' ../uv.lock)
[ -n "$pin" ] || fail "uv.lock pins no source of uharfbuzz"
sha=${pin%% *}
url=${pin#* }
case "$(uname -sm)" in
    "Linux x86_64") host="--target=x86_64-unknown-linux-gnu -march=x86-64-v3" ;;
    "Linux aarch64") host="--target=aarch64-unknown-linux-gnu -march=armv8.2-a+dotprod+lse" ;;
    "Darwin arm64") host="--target=arm64-apple-macosx15.0 -mcpu=apple-m1" ;;
    *) fail "nothing here compiles HarfBuzz for $(uname -sm)" ;;
esac
flags="-std=c++11 -DHB_EXPERIMENTAL_API=1 -DHAVE_MMAP=1 -DHAVE_UNISTD_H=1 -DHAVE_SYS_MMAN_H=1 -O3 -w -ffile-compilation-dir=."
# What the library is made from. The program's digests of its code hold the lines but the last, the host's flags as Blood compiles for it, since a build's stamps are the same on every machine.
harfbuzz="uharfbuzz $sha
$flags
$host"

has_harfbuzz() { [ -f $vendored/lib/libharfbuzz_ams.a ] && [ "$(cat $vendored/made 2>/dev/null)" = "$harfbuzz" ]; }

if has_harfbuzz; then
    case "${1:-}" in
        "") if [ -x $program ] && $program record --root=.. --check 2>/dev/null; then exit 0; fi ;;
        harfbuzz) exit 0 ;;
    esac
fi

# Another project's store, CPU and toolchain are not this one's, and no toolchain is downloaded.
pinned=$(sed -n '/^ *url: ".*\/blood\.git"$/,/^ *ref: /s|^ *ref: "refs/tags/v\(.*\)"$|\1|p' package.lock | sort -u)
case "$pinned" in
    "" | *[!0-9.]*) fail "package.lock takes its packages from no one release of Blood" ;;
esac
unset BLOOD_CPU BLOOD_DB MACOSX_DEPLOYMENT_TARGET
export PATH="$PATH:${HOME:-}/.blood/bin" BLOOD_TOOLCHAIN="$pinned" BLOOD_TOOLCHAIN_AUTO=0 BLOOD_JOBS="${BLOOD_JOBS:-2}" BLOOD_THREADS="${BLOOD_THREADS:-2}"
# A relative path in BLOOD_CC is from the caller's folder. The variable is set for Blood only where the caller set it, since Blood makes other code with it than without, whichever Clang it names.
case "${BLOOD_CC:-}" in
    */*) case "$BLOOD_CC" in /*) ;; *) export BLOOD_CC="$here/$BLOOD_CC" ;; esac ;;
esac
clang=${BLOOD_CC:-}
major() { "$1" -dumpversion | sed 's/[^0-9].*//'; }
# The oldest Clang that Blood takes for this host: 16, and on 64-bit Arm 18, or Apple's 17, which Apple's banner tells apart.
case "$(uname -m)" in
    arm64 | aarch64) oldest=18 wanted="Clang 18 or later, or Apple Clang 17 or later" ;;
    *) oldest=16 wanted="Clang 16 or later" ;;
esac
# Blood takes the newest versioned Clang on Linux, but for a `clang` in an earlier folder of the PATH that is no older, and `clang` where there is none and on macOS.
needs_clang() {
    version=40
    while [ -z "$clang" ] && [ "$(uname -s)" = Linux ] && [ $version -ge $oldest ]; do
        if clang=$(command -v clang-$version); then
            newest=${clang%/*}
            IFS=:
            for folder in $PATH; do
                [ "$folder" != "$newest" ] || break
                if [ -x "$folder/clang" ] && [ "$(major "$folder/clang")" -ge $version ]; then
                    clang=$folder/clang
                    break
                fi
            done
            unset IFS
        fi
        version=$((version - 1))
    done
    [ -n "$clang" ] || clang=$(command -v clang) || fail "no clang on the PATH: install $wanted, or name one in BLOOD_CC"
    found=$(major "$clang")
    least=$oldest
    if [ $oldest = 18 ]; then
        case "$("$clang" --version 2>/dev/null | head -n 1)" in "Apple clang "*) least=17 ;; esac
    fi
    [ "${found:-0}" -ge $least ] || fail "$clang is no $wanted: install one, or name one in BLOOD_CC"
}
needs_blood() {
    command -v blood >/dev/null || fail "no blood on the PATH or in ~/.blood/bin: install Blood $pinned (https://github.com/anomalyco/blood)"
    said=$(blood --version 2>&1) || true
    case "$said" in
        "blood $pinned" | "blood $pinned "*) ;;
        *) fail "this build takes Blood $pinned, and \`blood --version\` says: $said: run \`blood toolchain install $pinned\`" ;;
    esac
    blood pkg fetch --offline >/dev/null 2>&1 || blood pkg fetch >&2 || fail "the packages that package.lock pins did not download"
}

if [ "${1:-}" = blood ]; then
    ./bootstrap.sh harfbuzz
    needs_blood
    cd -- "$here"
    exec "$@"
fi

# One call at a time, so that the second of two finds the first one's work done.
if [ -z "${AMS_BOOTSTRAP:-}" ]; then
    mkdir -p $place
    export AMS_BOOTSTRAP=1
    if command -v flock >/dev/null; then exec flock $place/.bootstrap.lock ./bootstrap.sh "$@"; fi
    exec lockf -k $place/.bootstrap.lock ./bootstrap.sh "$@"
fi
unset AMS_BOOTSTRAP
# A call whose lock holder was killed may still be compiling.
for left in $place/.new.*; do
    if [ -d "$left" ] && ! kill -0 "${left##*.}" 2>/dev/null; then rm -rf "$left"; fi
done
rm -rf $work
mkdir $work
if command -v sha256sum >/dev/null; then sum=sha256sum; else sum="shasum -a 256"; fi
sha256() { $sum | cut -d ' ' -f 1; }

needs_clang

if ! has_harfbuzz; then
    source=harfbuzz/$sha.tar.gz
    if [ ! -f "$source" ] || [ "$(sha256 <"$source")" != "$sha" ]; then
        command -v curl >/dev/null || fail "no curl on the PATH to download $url with: install it, or save the file as engine/$source"
        echo "downloading HarfBuzz from $url" >&2
        curl -fsSL --retry 2 --connect-timeout 30 --max-time 900 -o $work/source.tar.gz "$url" || fail "$url did not download, and the first build after a uharfbuzz bump needs it"
        found=$(sha256 <$work/source.tar.gz)
        [ "$found" = "$sha" ] || fail "$url has the SHA-256 $found, and uv.lock pins $sha"
        mkdir -p harfbuzz
        mv $work/source.tar.gz "$source"
    fi
    echo "compiling HarfBuzz" >&2
    mkdir -p $work/harfbuzz/lib
    tar -xzf "$source" -C $work
    # The flags are words.
    # shellcheck disable=SC2086
    (cd $work/uharfbuzz-*/harfbuzz && "$clang" -c $flags $host -Isrc -o ../../harfbuzz.o src/harfbuzz.cc) || fail "HarfBuzz does not compile"
    ar rcs $work/harfbuzz/lib/libharfbuzz_ams.a $work/harfbuzz.o || fail "ar makes no library of HarfBuzz"
    echo "$harfbuzz" >$work/harfbuzz/made
    rm -rf $vendored
    mv $work/harfbuzz $vendored
fi
if [ "${1:-}" = harfbuzz ]; then
    rm -rf $work
    exit 0
fi

# Prints the path of every file the program is compiled from, tests aside, that `find`'s tests in the arguments hold of.
sources() {
    find ./*-blood -name '.?*' -prune -o -type f -name '*.blood' ! -name '*_tests.blood' "$@" -print | sed 's|^\./||' | LC_ALL=C sort
    find workspace.blood package.lock $vendored/made bootstrap.sh "$@" -print
}
# Their digest, as the program takes it (`program_sources` in `build-blood/program_record.blood`).
# shellcheck disable=SC2086
digest() { sources | tr '\n' '\0' | xargs -0 $sum | sha256; }

needs_blood
# An edit that is made and undone while the compiler reads leaves the digest as it was, and the file with a later change.
moved() { [ -n "$(sources -cnewer $work/begun)" ] || [ "$(digest)" != "$held" ]; }
for try in 1 2 3 4 5; do
    echo "compiling ams" >&2
    touch $work/begun
    held=$(digest)
    if ! blood build ams.main -o $work/ams >&2; then
        moved && continue
        rm -rf $work
        # The fault kit reads this line (`engine/tools/fault_kit.py`).
        echo "bootstrap.sh: ams does not compile" >&2
        exit 1
    fi
    if ! moved && $work/ams record --root=.. --sources="$held" --compiler="$("$clang" --version | head -n 1)" --install=$program && ! moved; then
        rm -rf $work
        exit 0
    fi
    moved || exit 1
    # The program may be in its place by then, with a record that is not to be taken for its own.
    rm -f $place/ams.*.json
    echo "a source changed meanwhile, on try $try" >&2
done
rm -rf $work
fail "a source changed during every try, or has a time in the future"
