# Native ARM64 Linux environment for checks run on the developer machine.
FROM ubuntu@sha256:0a9887931b0e38af2e3487ed39e29436b0535c4f3f52e57745baaf79d1898956
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential clang-14 libclang-common-14-dev llvm-14 cmake pkg-config \
    libsdl2-dev libssl-dev zlib1g-dev python3 python3-pil openssl git curl \
    ca-certificates cppcheck && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 1000 mcu-check && mkdir /work && chown mcu-check:mcu-check /work
ENV HOST_CC=clang-14
WORKDIR /work
USER mcu-check
