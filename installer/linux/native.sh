#!/usr/bin/env bash
# Makes the programs that no package offers: bash installer/linux/native.sh FOLDER
#
# FOLDER/llama runs the language model. FOLDER/lib/libexpat.so.1 is for the image library GDAL,
# which expects it from the system, where a small server may lack it.
#
# The published llama.cpp needs glibc 2.38, which Ubuntu 22.04, RHEL 8 and RHEL 9 do not have. This
# one needs 2.28. Compiler, CUDA and source are fixed and checked against their hashes. To take
# newer compilers, create an environment with sysroot_linux-64=2.28 gxx_linux-64 cuda-nvcc_linux-64
# cuda-cudart-dev libcublas-dev cuda-nvml-dev cuda-version=12.8 cmake ninja from conda-forge, and
# write the `url` and `sha256` of each file in its conda-meta into compiler.lock.
# CARDS names the kinds of NVIDIA card. The L40S is 89. For every other card from the T4 on, the
# driver finishes the program when it starts for the first time. The processor needs AVX2.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
target=$(mkdir -p "$1" && cd "$1" && pwd)
cards=${CARDS:-75-virtual;89-real}
release=b13636
source_sum=7a5f9e2874bec9f21715406c3d04a04d861fd4cd14f9281c8f88d6e08441fbd3
tool=micromamba-2.10.0-1.tar.bz2
tool_sum=ac4e93e4e20c41525042e7c789efc6a3a615a954dfed52afebe83ddafe4199ad
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fetch() { # ADDRESS FILE SHA256
    curl -fsSL --retry 4 -o "$2" "$1"
    echo "$3  $2" | sha256sum --check --quiet
}

cd "$work"
fetch "https://github.com/ggml-org/llama.cpp/archive/refs/tags/$release.tar.gz" source.tar.gz "$source_sum"
fetch "https://conda.anaconda.org/conda-forge/linux-64/$tool" "$tool" "$tool_sum"
mkdir source tool
tar -xzf source.tar.gz -C source --strip-components 1
tar -xjf "$tool" -C tool bin/micromamba
export MAMBA_ROOT_PREFIX=$work/packages
tool/bin/micromamba create --yes --quiet --prefix "$work/env" --file "$here/compiler.lock"

# The libraries of the C++ compiler lie beside the program, because older systems lack them. The
# NVIDIA libraries come from PyTorch. Nothing that fetches files or listens for others is built.
# shellcheck disable=SC2016 # $ORIGIN is for the loader, not for this shell
tool/bin/micromamba run --prefix "$work/env" cmake -S source -B build -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_BUILD_RPATH_USE_ORIGIN=ON -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
    '-DCMAKE_INSTALL_RPATH=$ORIGIN' \
    -DBUILD_SHARED_LIBS=ON -DGGML_BACKEND_DL=ON -DGGML_NATIVE=OFF \
    -DGGML_CUDA=ON "-DCMAKE_CUDA_ARCHITECTURES=$cards" \
    -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_APP=OFF \
    -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF \
    -DLLAMA_BUILD_IS_DEV=OFF -DGGML_RPC=OFF
tool/bin/micromamba run --prefix "$work/env" cmake --build build --target llama-server ggml-cuda

mkdir -p "$target/llama" "$target/lib"
cp -P build/bin/llama-server build/bin/*.so* "$target/llama"
cp -L "$work"/env/lib/{libstdc++.so.6,libgcc_s.so.1,libgomp.so.1} "$target/llama"
cp source/LICENSE "$target/llama/LICENSE"
cp -L "$work/env/lib/libexpat.so.1" "$target/lib"
chmod -R u+w "$target"
