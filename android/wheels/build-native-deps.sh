#!/bin/bash
# Builds the C libraries that pikepdf and Pillow need, for the Android ABI that
# cibuildwheel is building right now. Runs as cibuildwheel's before-build step,
# which sets CIBW_HOST_TRIPLET and CC (the NDK compiler).
#
# One ABI per run: the workflow builds each ABI in its own job.
#
# Result, in $ZW_DEPS:
#   lib/libqpdf.a   qpdf with libjpeg merged in, so pikepdf links one archive
#   lib/libjpeg.a   for Pillow
#   lib/libz.so, include/zlib.h   the NDK's own zlib, where Pillow looks for it
set -euxo pipefail

QPDF_VERSION=12.4.2
JPEG_VERSION=3.1.2
API=24

case "$CIBW_HOST_TRIPLET" in
  aarch64-linux-android) abi=arm64-v8a ;;
  x86_64-linux-android) abi=x86_64 ;;
  *) echo "Unsupported target $CIBW_HOST_TRIPLET" >&2; exit 1 ;;
esac

prefix="$ZW_DEPS"
if [ -f "$prefix/lib/libqpdf.a" ]; then
  exit 0
fi

# CC is <ndk>/toolchains/llvm/prebuilt/<host>/bin/<triplet><api>-clang
llvm_bin=$(dirname "$CC")
sysroot=$(cd "$llvm_bin/../sysroot" && pwd)
work=$(mktemp -d)
# cibuildwheel's environment already targets Android: CC, CFLAGS, LDFLAGS and
# a CMake toolchain file in CMAKE_TOOLCHAIN_FILE. That toolchain only lets
# CMake search Python's own prefix, so the NDK's zlib is passed explicitly.
cmake_android=(
  -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON
  -DCMAKE_INSTALL_PREFIX="$prefix"
  -DCMAKE_INSTALL_LIBDIR=lib
)
zlib_lib="$sysroot/usr/lib/$CIBW_HOST_TRIPLET/$API/libz.so"
# pkg-config must not find the build machine's own libraries.
export PKG_CONFIG_LIBDIR=/nonexistent PKG_CONFIG_PATH=
: "${CMAKE_TOOLCHAIN_FILE:?cibuildwheel should set this}"

fetch() {
  curl -fsSL --retry 5 -o "$work/$2" "$1"
  tar xzf "$work/$2" -C "$work"
}

# libjpeg-turbo, static. No SIMD on x86_64 because that needs nasm; x86_64 is
# only used for the emulator.
fetch "https://github.com/libjpeg-turbo/libjpeg-turbo/releases/download/$JPEG_VERSION/libjpeg-turbo-$JPEG_VERSION.tar.gz" jpeg.tgz
simd=ON
[ "$abi" = x86_64 ] && simd=OFF
cmake -S "$work/libjpeg-turbo-$JPEG_VERSION" -B "$work/jpeg-build" "${cmake_android[@]}" \
  -DENABLE_SHARED=OFF -DENABLE_STATIC=ON -DWITH_TURBOJPEG=OFF -DWITH_SIMD=$simd
cmake --build "$work/jpeg-build" --parallel
cmake --install "$work/jpeg-build"

# qpdf, static, with its own (native) crypto like pikepdf's official wheels.
fetch "https://github.com/qpdf/qpdf/releases/download/v$QPDF_VERSION/qpdf-$QPDF_VERSION.tar.gz" qpdf.tgz
# qpdf turns position-independent code off for a static-only build, but the
# archive ends up inside pikepdf's shared library, so force -fPIC.
CFLAGS="$CFLAGS -fPIC" CXXFLAGS="$CXXFLAGS -fPIC" \
cmake -S "$work/qpdf-$QPDF_VERSION" -B "$work/qpdf-build" "${cmake_android[@]}" \
  -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON -DBUILD_DOC=OFF \
  -DREQUIRE_CRYPTO_NATIVE=1 -DUSE_IMPLICIT_CRYPTO=OFF \
  -DLIBJPEG_H_PATH="$prefix/include" -DLIBJPEG_LIB_PATH="$prefix/lib/libjpeg.a" \
  -DZLIB_H_PATH="$sysroot/usr/include" -DZLIB_LIB_PATH="$zlib_lib"
cmake --build "$work/qpdf-build" --parallel --target libqpdf
cmake --install "$work/qpdf-build" --component lib
cmake --install "$work/qpdf-build" --component dev

# Merge libjpeg into libqpdf.a: the linker reads static archives in order, and
# pikepdf's link line only names qpdf.
mkdir "$work/jpeg-objects"
(cd "$work/jpeg-objects" && "$llvm_bin/llvm-ar" x "$prefix/lib/libjpeg.a")
"$llvm_bin/llvm-ar" rs "$prefix/lib/libqpdf.a" "$work"/jpeg-objects/*.o

# Pillow finds zlib through ZLIB_ROOT; point it at the NDK's copy.
cp "$sysroot/usr/include/zlib.h" "$sysroot/usr/include/zconf.h" "$prefix/include/"
ln -sf "$zlib_lib" "$prefix/lib/libz.so"

rm -rf "$work"
ls -l "$prefix/lib"
