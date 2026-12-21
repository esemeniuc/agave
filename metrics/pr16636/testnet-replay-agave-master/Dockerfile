FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo PATH=/usr/local/cargo/bin:$PATH
RUN apt-get update && apt-get install --no-install-recommends -y \
    build-essential clang libclang-dev cmake protobuf-compiler libudev-dev pkg-config libssl-dev \
    git curl ca-certificates perl python3 && rm -rf /var/lib/apt/lists/*
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain 1.100.1 && \
    chmod -R a+rX /usr/local/rustup /usr/local/cargo && rustc --version
