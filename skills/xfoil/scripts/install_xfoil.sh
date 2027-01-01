#!/bin/bash
# Build XFOIL 6.99 from MIT's source and install it. Usage: install_xfoil.sh [bin directory]
# macOS needs: Xcode command line tools, brew install gcc libx11
# Ubuntu needs: apt-get install gfortran gcc make libx11-dev
set -euo pipefail

BIN_DIR="${1:-$HOME/.local/bin}"
URL=https://web.mit.edu/drela/Public/web/xfoil/xfoil6.99.tgz
SHA256=5c0250643f52ce0e75d7338ae2504ce7907f2d49a30f921826717b8ac12ebe40

need="curl perl make gfortran cc"
[ "$(uname)" = Darwin ] && need="$need brew"
for tool in $need; do
  command -v "$tool" >/dev/null || { echo "missing: $tool (see the top of this script)" >&2; exit 1; }
done
sha256() { if command -v shasum >/dev/null; then shasum -a 256 "$1"; else sha256sum "$1"; fi | cut -d' ' -f1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --max-time 120 -o "$work/xfoil.tgz" "$URL"
[ "$(sha256 "$work/xfoil.tgz")" = "$SHA256" ] || { echo "the download does not match its checksum" >&2; exit 1; }
tar xzf "$work/xfoil.tgz" -C "$work"
cd "$work/Xfoil"

# gfortran refuses to write after reading to the end of a file, which breaks adding to an
# existing polar. Step back before the end-of-file record.
perl -0pi -e 's/ 90   RETURN\n(      END\n\n\n      SUBROUTINE BOTTOMX)/ 90   BACKSPACE(LU)\n      RETURN\n$1/; s/(SUBROUTINE BOTTOMX.*?) 90   RETURN/$1 90   BACKSPACE(LU)\n      RETURN/s' src/xpol.f
[ "$(grep -c 'BACKSPACE(LU)' src/xpol.f)" = 2 ] || { echo "polar patch did not apply" >&2; exit 1; }

x11="-L/usr/lib -lX11"; x11_include=""; static=""
if [ "$(uname)" = Darwin ]; then
  prefix=$(brew --prefix)
  x11="-L$prefix/lib -lX11"; x11_include="-I$prefix/include"
  # Keeps the binary working when Homebrew upgrades gcc.
  static="-static-libgfortran -static-libgcc -static-libquadmath"
  export SDKROOT="${SDKROOT:-$(xcrun --show-sdk-path)}"
  # An older gcc can reject the version number of a newer macOS, so go no higher than 15.
  macos=$(sw_vers -productVersion | cut -d. -f1)
  export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-$(( macos < 15 ? macos : 15 )).0}"
fi
fortran="-O2 -fdefault-real-8 -fbounds-check -std=legacy -fallow-argument-mismatch -w"
c="-O2 -std=gnu89 -DUNDERSCORE -w -Wno-implicit-function-declaration -Wno-implicit-int -Wno-return-type $x11_include"

build() {  # build <directory> <log> <make arguments...>
  local dir=$1 log=$2; shift 2
  make -C "$dir" "$@" >"$log" 2>&1 || { tail -20 "$log" >&2; exit 1; }
}
cp plotlib/config.make.gfortranDP plotlib/config.make
build plotlib plot.log libPlt_gDP.a FC=gfortran CC=cc FFLAGS="$fortran" CFLAGS="$c"
build bin xfoil.log xfoil FC=gfortran CC=cc FFLAGS="$fortran" FFLOPT="$fortran" CFLAGS="$c" \
  PLTOBJ=../plotlib/libPlt_gDP.a PLTLIB="$x11" FTNLIB="$static" INSTALLCMD=true

printf 'QUIT\n' | bin/xfoil >/dev/null || { echo "the new xfoil does not run" >&2; exit 1; }
mkdir -p "$BIN_DIR"
install -m 755 bin/xfoil "$BIN_DIR/xfoil"
echo "installed $BIN_DIR/xfoil"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "add $BIN_DIR to your PATH" ;; esac
