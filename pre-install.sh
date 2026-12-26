#!/bin/sh
set -eu
cd "$(dirname "$0")"
src=build/lemon-1.3.1
mkdir -p build
tar -xzf lemon-1.3.1.tar.gz -C build

# CMake 4 dropped support for LEMON's old policy settings.
sed -i -e 's/^CMAKE_MINIMUM_REQUIRED(VERSION 2.8)$/CMAKE_MINIMUM_REQUIRED(VERSION 3.13)/' \
       -e '/^CMAKE_POLICY(SET CMP0048 OLD)$/d' "$src/CMakeLists.txt"

cmake -S "$src" -B "$src/build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_STANDARD=17 -DBUILD_SHARED_LIBS=OFF \
    -DLEMON_ENABLE_GLPK=NO -DLEMON_ENABLE_ILOG=NO \
    -DLEMON_ENABLE_COIN=NO -DLEMON_ENABLE_SOPLEX=NO
cmake --build "$src/build" --target lemon
