#!/bin/bash
# Runs before PyMuPDF's build (cibuildwheel before-build, Android environment).
#
# MuPDF's Makefile and its Python bindings link with -lpthread, -lrt and
# -lutil, as on Linux. On Android those functions are in libc and the
# libraries don't exist, so give the linker stand-ins in a directory it
# already searches.
#
# On Android a shared library must name every library it uses (the build
# links with --no-undefined). The bindings' link line, written for Linux,
# leaves out libpython and libmupdf. The -lutil stand-in is therefore a
# linker script that pulls in both. libmupdf doesn't exist yet: it is built
# first, in a folder named after the target that PyMuPDF's setup.py picks.
set -euxo pipefail
libdir=$(echo "$LDFLAGS" | tr ' ' '\n' | sed -n 's/^-L//p' | head -n 1)
test -d "$libdir"
libpython=$(cd "$libdir" && ls libpython3*.so | head -n 1)
test -n "$libpython"
llvm_ar="$(dirname "$CC")/llvm-ar"
arch=${CIBW_HOST_TRIPLET%%-*}
mupdf_build="$PYMUPDF_SETUP_MUPDF_BUILD/build/$arch-shared-tesseract-Py_LIMITED_API_0x030d0000-release"
# Python's lib folder is on the Makefile's link lines; pipcl's link line only
# searches the NDK's own lib folder, so the stand-ins go in both. (This build
# machine is thrown away afterwards.)
sysroot_lib="$(dirname "$CC")/../sysroot/usr/lib/$CIBW_HOST_TRIPLET"
for dir in "$libdir" "$sysroot_lib"; do
  for name in pthread rt; do
    [ -e "$dir/lib$name.a" ] || [ -e "$dir/lib$name.so" ] || "$llvm_ar" rc "$dir/lib$name.a"
  done
  echo "INPUT($libdir/$libpython $mupdf_build/libmupdf.so)" > "$dir/libutil.so"
done

# PyMuPDF's own extension is linked by pipcl, which uses $LD as a compiler
# driver when it is set. In the Android environment LD is the bare linker, so
# make pipcl (only in this throwaway build environment) link with $CXX.
pipcl_init=$(python -c "import pipcl; print(pipcl.__file__)")
sed -i "s/            linker = '\$LD'/            linker = '\$CXX'/" "$pipcl_init"
grep -n "linker = '\$CXX'" "$pipcl_init"
