#!/bin/bash
# Build SU2 with MPI from source. Usage: install_su2.sh [prefix] [bin directory]
# The official macOS downloads are Intel-only; this gives a native Apple Silicon build.
# macOS needs: Xcode command line tools, brew install open-mpi pkgconf
# Ubuntu needs: apt-get install g++ libopenmpi-dev openmpi-bin pkg-config
set -euo pipefail

VERSION=8.6.0
COMMIT=7048fd35f56d4bf52e586429d6746a36a10255f8
PREFIX="${1:-$HOME/.local/opt/su2-$VERSION}"
BIN_DIR="${2:-$HOME/.local/bin}"
JOBS="${JOBS:-$(( ($(getconf _NPROCESSORS_ONLN) * 3 + 3) / 4 ))}"

for tool in git python3 mpicxx pkg-config; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git clone -q --depth 1 -b "v$VERSION" https://github.com/su2code/SU2.git "$work/su2"
cd "$work/su2"
[ "$(git rev-parse HEAD)" = "$COMMIT" ] || { echo "the v$VERSION tag has moved; check before building" >&2; exit 1; }

# meson.py fetches SU2's pinned submodules, including its own copy of Meson and Ninja.
./meson.py setup build --prefix="$PREFIX" --buildtype=release -Dwith-mpi=enabled \
  -Denable-autodiff=false -Denable-directdiff=false
ninja=$(command -v ninja || echo ./ninja)
"$ninja" -C build -j "$JOBS" install

"$PREFIX/bin/SU2_CFD" --help >/dev/null || { echo "the new SU2_CFD does not run" >&2; exit 1; }
mkdir -p "$BIN_DIR"
for program in SU2_CFD SU2_SOL SU2_DEF SU2_GEO SU2_DOT; do
  ln -sf "$PREFIX/bin/$program" "$BIN_DIR/$program"
done
echo "installed SU2 $VERSION in $PREFIX, linked from $BIN_DIR"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "add $BIN_DIR to your PATH" ;; esac
