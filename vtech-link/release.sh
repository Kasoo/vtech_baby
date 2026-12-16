#!/bin/sh
# Build the _vtech_link Python module for each target, each in a container for its libc:
#
#   ./release.sh [SET...]      SET: x86_64-glibc aarch64-glibc x86_64-musl aarch64-musl x86_64-windows sdist
#                              (default: the four Linux wheel sets)
#
# glibc builds in manylinux2014 (glibc 2.17), so the module loads on any glibc host since; musl builds in
# Alpine 3.24 (Home Assistant's base), linked dynamically. A set for the host's arch builds natively. On an
# x86_64 host the aarch64 sets cross-compile in rust-cross images with the same libc floors (glibc 2.17,
# musl 1.2); an aarch64 host builds only the aarch64 sets. HOST_ARCH overrides `uname -m`, to run the
# native aarch64 path under emulation. The pinned Rust toolchain comes from rustup and maturin from pip,
# both cached under build/cache/SET (SET-on-aarch64 on an aarch64 host, whose tools differ). RUN_OPTS is added to every `podman run` (CI passes --network=host).
#
# Builds the committed tree (git archive of REV, default HEAD at start), not the working tree, unless
# WORKTREE=1. Each set is built twice and the two hashes compared. Writes dist/SET/_vtech_link.abi3.so (stripped)
# and the wheel it came from, dist/SET/*.whl.
# maturin's auditwheel check covers the glibc sets. The musl sets skip it (it would graft libgcc_s), so every set is
# checked here to need no library other than libc, libgcc_s and the glibc split-outs.
#
# The x86_64-windows set cross-compiles on an x86_64 host in Debian with clang and lld, through maturin's
# built-in cargo-xwin, which downloads the MSVC CRT and Windows SDK import libraries (cached in /cache/xwin). It
# writes dist/x86_64-windows/_vtech_link.pyd and its wheel, and checks the module imports no DLL beyond
# Python's stable ABI, the C runtime and system DLLs. It is built but never run in CI.
#
# The sdist set writes dist/sdist/*.tar.gz (maturin sdist, built twice and compared), then builds a wheel
# from it in a clean venv and imports the module, which proves the sdist builds on its own (it fetches
# crates and the patched dimpl over the network, as a user's build would).
set -e
export LC_ALL=C
HERE=$(cd "$(dirname "$0")" && pwd)
ALPINE=docker.io/library/alpine:3.24
DEBIAN=docker.io/library/debian:trixie
CROSS=ghcr.io/rust-cross
MATURIN=${MATURIN:-1.16.0}
[ $# -gt 0 ] || set -- x86_64-glibc aarch64-glibc x86_64-musl aarch64-musl
TOP=$(git -C "$HERE" rev-parse --show-toplevel)
REV=${REV:-$(git -C "$HERE" rev-parse HEAD)}   # one revision for every set
EPOCH=$(git -C "$HERE" log -1 --format=%ct "$REV")
HOST_ARCH=${HOST_ARCH:-$(uname -m)}
case $HOST_ARCH in
  x86_64) platform=amd64 ;;
  aarch64|arm64) HOST_ARCH=aarch64 platform=arm64 ;;
  *) echo "unsupported host arch $HOST_ARCH" >&2; exit 2 ;;
esac
RUN_OPTS=${RUN_OPTS:-}

# Runs inside the container: /src is the source, /cache the per-set cache, /dist the output.
INNER='
set -eu
export CARGO_HOME=/cache/cargo RUSTUP_HOME=/cache/rustup PIP_CACHE_DIR=/cache/pip PATH=/cache/cargo/bin:$PATH
if [ "$LIBC" = musl ]; then
  [ -n "$TARGET" ] || apk add -q build-base python3 py3-pip curl git binutils
  export RUSTFLAGS="-C target-feature=-crt-static"
  compat="musllinux_1_2 --auditwheel skip"  # maturin would graft libgcc_s; the host has it
else
  [ -n "$TARGET" ] || export PATH=/opt/python/cp313-cp313/bin:$PATH
  compat=manylinux2014
fi
if [ -n "$TARGET" ]; then
  # Cross image: link with its target gcc, which our CARGO_HOME would otherwise lose.
  export "CARGO_TARGET_$(echo "$TARGET" | tr a-z- A-Z_)_LINKER=$TARGET_CC"
  targetarg="--target $TARGET"
fi
targetarg=${targetarg:-}
export RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=/src=. --remap-path-prefix=/cache/cargo=/cargo"
chan=$(sed -n "s/^channel *= *\"\(.*\)\"/\1/p" /src/rust-toolchain.toml)
[ -x /cache/cargo/bin/rustup ] || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain none >/dev/null 2>&1
rustup -q toolchain install "$chan" --profile minimal ${TARGET:+--target "$TARGET"}
export RUSTUP_TOOLCHAIN=$chan
if python3 -m venv /tmp/venv 2>/dev/null; then
  /tmp/venv/bin/pip install -q "maturin==$MATURIN"
else
  python3 -m pip install -q --prefix /tmp/venv "maturin==$MATURIN"  # no ensurepip in the cross images
fi
export PATH=/tmp/venv/bin:/tmp/venv/local/bin:$PATH
echo "$(rustc -V), $(maturin -V), $(python3 -V)"
# Every crate in the module at one version, except syn (a build-time macro dependency).
(cd /src && cargo tree -q -d -e normal --locked --depth 0 --prefix none -p vtech-link-py ${TARGET:+--target "$TARGET"}) > /tmp/dups
dup=$(sed -n "s/^\([A-Za-z0-9_-]*\) v.*/\1/p" /tmp/dups | sort -u | grep -vx syn || true)
[ -z "$dup" ] || { echo "duplicated crates: $dup" >&2; exit 1; }
build() {
  rm -rf /src/target
  (cd /src && maturin build --release --strip --locked --compatibility $compat $targetarg -m py/Cargo.toml -o /src/target/wheels) >&2
  python3 -c "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); n=[n for n in z.namelist() if n.endswith(\"_vtech_link.abi3.so\")]; assert len(n)==1, z.namelist(); open(sys.argv[2],\"wb\").write(z.read(n[0]))" \
    /src/target/wheels/*.whl "$1"
  cp /src/target/wheels/*.whl "$2"
}
mkdir -p /dist /tmp/second
build /dist/_vtech_link.abi3.so /dist
build /tmp/second.so /tmp/second
if cmp -s /dist/_vtech_link.abi3.so /tmp/second.so && cmp -s /dist/*.whl /tmp/second/*.whl; then echo "reproducible: yes"; else echo "reproducible: NO"; fi
' 

# Runs inside Alpine for the sdist set: /src is the source, /cache the cache, /dist the output.
SDIST='
set -eu
export CARGO_HOME=/cache/cargo RUSTUP_HOME=/cache/rustup PIP_CACHE_DIR=/cache/pip PATH=/cache/cargo/bin:$PATH
export RUSTFLAGS="-C target-feature=-crt-static"
apk add -q build-base python3 py3-pip curl git
chan=$(sed -n "s/^channel *= *\"\(.*\)\"/\1/p" /src/rust-toolchain.toml)
[ -x /cache/cargo/bin/rustup ] || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain none >/dev/null 2>&1
rustup -q toolchain install "$chan" --profile minimal
export RUSTUP_TOOLCHAIN=$chan
python3 -m venv /tmp/venv && /tmp/venv/bin/pip install -q "maturin==$MATURIN"
(cd /src && /tmp/venv/bin/maturin sdist -m py/Cargo.toml -o /dist) >&2
(cd /src && /tmp/venv/bin/maturin sdist -m py/Cargo.toml -o /tmp/second) >&2
if cmp -s /dist/*.tar.gz /tmp/second/*.tar.gz; then echo "reproducible: yes"; else echo "reproducible: NO"; fi
python3 -m venv /tmp/check && cd /tmp && /tmp/check/bin/pip install -q /dist/*.tar.gz
/tmp/check/bin/python -I -c "import _vtech_link; print(\"sdist builds and imports:\", _vtech_link.__name__)"
'

# Runs inside Debian for the x86_64-windows set: /src is the source, /cache the cache, /dist the output.
WINDOWS='
set -eu
export CARGO_HOME=/cache/cargo RUSTUP_HOME=/cache/rustup PIP_CACHE_DIR=/cache/pip XWIN_CACHE_DIR=/cache/xwin PATH=/cache/cargo/bin:$PATH
apt-get update -qq && apt-get install -y -qq --no-install-recommends clang lld llvm python3 python3-venv curl ca-certificates git >/dev/null
# Two builds match only without the link time (/Brepro puts a content hash there) and the PDB record, whose GUID
# is random (/DEBUG:NONE; the module ships stripped, with no PDB).
export RUSTFLAGS="--remap-path-prefix=/src=. --remap-path-prefix=/cache/cargo=/cargo -C link-arg=/Brepro -C link-arg=/DEBUG:NONE"
chan=$(sed -n "s/^channel *= *\"\(.*\)\"/\1/p" /src/rust-toolchain.toml)
[ -x /cache/cargo/bin/rustup ] || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain none >/dev/null 2>&1
rustup -q toolchain install "$chan" --profile minimal --target x86_64-pc-windows-msvc
export RUSTUP_TOOLCHAIN=$chan
python3 -m venv /tmp/venv && /tmp/venv/bin/pip install -q "maturin==$MATURIN"
export PATH=/tmp/venv/bin:$PATH
echo "$(rustc -V), $(maturin -V), $(clang --version | head -1)"
build() {
  rm -rf /src/target
  (cd /src && maturin build --release --strip --locked --target x86_64-pc-windows-msvc -m py/Cargo.toml -o /src/target/wheels) >&2
  python3 -c "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); n=[n for n in z.namelist() if n.endswith(\"_vtech_link.pyd\")]; assert len(n)==1, z.namelist(); open(sys.argv[2],\"wb\").write(z.read(n[0]))" \
    /src/target/wheels/*.whl "$1"
  cp /src/target/wheels/*.whl "$2"
}
mkdir -p /dist /tmp/second
build /dist/_vtech_link.pyd /dist
build /tmp/second.pyd /tmp/second
if cmp -s /dist/_vtech_link.pyd /tmp/second.pyd && cmp -s /dist/*.whl /tmp/second/*.whl; then echo "reproducible: yes"; else echo "reproducible: NO"; fi
# Python stable ABI, the C runtime (Python ships vcruntime140) and system DLLs only.
llvm-objdump -p /dist/_vtech_link.pyd | sed -n "s/^ *DLL Name: //p" | tr A-Z a-z | sort > /dist/needed.txt
badneed=$(grep -Ev "^(python3\.dll|vcruntime140(_1)?\.dll|api-ms-win-[a-z0-9-]*\.dll|kernel32\.dll|ntdll\.dll|ws2_32\.dll|bcrypt\.dll|bcryptprimitives\.dll|advapi32\.dll|iphlpapi\.dll|userenv\.dll|secur32\.dll)$" /dist/needed.txt || true)
[ -z "$badneed" ] || { echo "unexpected DLL imports:"; echo "$badneed"; exit 1; }
'

for set in "$@"; do
  if [ "$set" = x86_64-windows ]; then
    [ $HOST_ARCH = x86_64 ] || { echo "$set needs an x86_64 host" >&2; exit 2; }
    echo "== $set ($DEBIAN, cargo-xwin)"
    work="$HERE/build/src/$set"
    out="$HERE/dist/$set"
    cache="$HERE/build/cache/$set"
    rm -rf "$work" "$out"
    mkdir -p "$work" "$out" "$cache"
    if [ -n "$WORKTREE" ]; then
      tar -C "$HERE" --exclude=./target --exclude=./dist --exclude=./build -cf - . | tar -C "$work" -xf -
    else
      git -C "$TOP" archive "$REV:${HERE#$TOP/}" | tar -C "$work" -xf -
    fi
    podman run --rm --arch "$platform" $RUN_OPTS -e MATURIN="$MATURIN" -e VTECH_LINK_REV="$(git -C "$HERE" rev-parse --short=12 "$REV")" -e SOURCE_DATE_EPOCH="$EPOCH" \
      -v "$work":/src:z -v "$cache":/cache:z -v "$out":/dist:z -w /src "$DEBIAN" sh -c "$WINDOWS"
    rm -rf "$work"
    echo "needed: $(tr '\n' ' ' < "$out/needed.txt")"
    (cd "$out" && ls -l _vtech_link.pyd | awk '{print "size:", $5}' && sha256sum _vtech_link.pyd)
    continue
  fi
  if [ "$set" = sdist ]; then
    echo "== sdist ($ALPINE)"
    work="$HERE/build/src/sdist"
    out="$HERE/dist/sdist"
    cache="$HERE/build/cache/sdist"
    [ $HOST_ARCH = x86_64 ] || cache="$cache-on-$HOST_ARCH"
    rm -rf "$work" "$out"
    mkdir -p "$work" "$out" "$cache"
    if [ -n "$WORKTREE" ]; then
      tar -C "$HERE" --exclude=./target --exclude=./dist --exclude=./build -cf - . | tar -C "$work" -xf -
    else
      git -C "$TOP" archive "$REV:${HERE#$TOP/}" | tar -C "$work" -xf -
    fi
    podman run --rm --arch "$platform" $RUN_OPTS -e MATURIN="$MATURIN" -e SOURCE_DATE_EPOCH="$EPOCH" \
      -v "$work":/src:z -v "$cache":/cache:z -v "$out":/dist:z -w /src "$ALPINE" sh -c "$SDIST"
    rm -rf "$work"
    (cd "$out" && sha256sum ./*.tar.gz)
    continue
  fi
  arch=${set%-*}
  libc=${set#*-}
  case $libc in
    musl|glibc) ;;
    *) echo "unknown libc in $set" >&2; exit 2 ;;
  esac
  case $arch in
    x86_64|aarch64) ;;
    *) echo "unknown arch in $set" >&2; exit 2 ;;
  esac
  if [ $arch = "$HOST_ARCH" ]; then
    target=
    if [ $libc = musl ]; then image=$ALPINE; else image=quay.io/pypa/manylinux2014_$arch; fi
  elif [ $arch = aarch64 ]; then
    target=aarch64-unknown-linux-$( [ $libc = musl ] && echo musl || echo gnu )
    if [ $libc = musl ]; then image=$CROSS/rust-musl-cross:aarch64-musl; else image=$CROSS/manylinux2014-cross:aarch64; fi
  else
    echo "$set needs an x86_64 host" >&2; exit 2
  fi
  echo "== $set ($image)"
  work="$HERE/build/src/$set"
  out="$HERE/dist/$set"
  rm -rf "$work" "$out"
  cache="$HERE/build/cache/$set"
  [ $HOST_ARCH = x86_64 ] || cache="$cache-on-$HOST_ARCH"
  mkdir -p "$work" "$out" "$cache"
  if [ -n "$WORKTREE" ]; then
    tar -C "$HERE" --exclude=./target --exclude=./dist --exclude=./build -cf - . | tar -C "$work" -xf -
  else
    git -C "$TOP" archive "$REV:${HERE#$TOP/}" | tar -C "$work" -xf -
  fi
  podman run --rm --arch "$platform" $RUN_OPTS -e LIBC="$libc" -e TARGET="$target" -e MATURIN="$MATURIN" -e VTECH_LINK_REV="$(git -C "$HERE" rev-parse --short=12 "$REV")" -e SOURCE_DATE_EPOCH="$EPOCH" \
    -v "$work":/src:z -v "$cache":/cache:z -v "$out":/dist:z -w /src "$image" sh -c "$INNER"
  rm -rf "$work"

  # Check DT_NEEDED with the build image's binutils. The cross musl names libc `libc.so`, which musl's
  # loader resolves to itself, as it does Alpine's `libc.musl-*.so.1`.
  podman run --rm --arch "$platform" $RUN_OPTS -v "$out":/dist:z "$image" sh -c '
    export LC_ALL=C
    command -v readelf >/dev/null || apk add -q binutils
    readelf -d /dist/_vtech_link.abi3.so | sed -n "s/.*(NEEDED).*\[\(.*\)\]/\1/p" | sort > /dist/needed.txt
    badneed=$(grep -Ev "^(libc\.so\.6|libc\.musl-.*\.so\.1|libc\.so|libgcc_s\.so\.1|libpthread\.so\.0|libdl\.so\.2|librt\.so\.1|libm\.so\.6|ld-linux-.*\.so\.[0-9])$" /dist/needed.txt || true)
    [ -z "$badneed" ] || { echo "unexpected DT_NEEDED:"; echo "$badneed"; exit 1; }' || { echo "$set failed the DT_NEEDED check" >&2; exit 1; }
  echo "needed: $(tr '\n' ' ' < "$out/needed.txt")"
  (cd "$out" && ls -l _vtech_link.abi3.so | awk '{print "size:", $5}' && sha256sum _vtech_link.abi3.so)
done
