# syntax=docker/dockerfile:1.7
FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG GHIDRA_VERSION=11.2.1
ARG GHIDRA_DATE=20241105
ARG GHIDRA_SHA256=""

# Base system, C/C++ cross-compilers, LLVM/Clang, QEMU user-mode, OpenJDK 21, Python 3.12
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    wget \
    unzip \
    git \
    build-essential \
    clang \
    llvm \
    lld \
    binutils-multiarch \
    gcc-aarch64-linux-gnu \
    g++-aarch64-linux-gnu \
    libc6-arm64-cross \
    qemu-user \
    qemu-user-static \
    openjdk-21-jre-headless \
    python3 \
    python3-pip \
    python3-venv \
    python3-dev \
    nodejs \
    npm \
    file \
    && npm install -g @openai/codex \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/*

# Install Rust toolchain (x86_64 + aarch64 targets)
ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH=/usr/local/cargo/bin:$PATH

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- \
    -y --profile minimal --default-toolchain stable \
    && rustup target add x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu

# Configure Cargo cross-linker for aarch64
RUN mkdir -p /usr/local/cargo && cat <<'EOF' > /usr/local/cargo/config.toml
[target.aarch64-unknown-linux-gnu]
linker = "aarch64-linux-gnu-gcc"
EOF

# Install Ghidra Headless
ENV GHIDRA_INSTALL_DIR=/opt/ghidra
RUN GHIDRA_ZIP="ghidra_${GHIDRA_VERSION}_PUBLIC_${GHIDRA_DATE}.zip" \
    && GHIDRA_URL="https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_${GHIDRA_VERSION}_build/${GHIDRA_ZIP}" \
    && curl -fSL "${GHIDRA_URL}" -o "/tmp/${GHIDRA_ZIP}" \
    && if [ -n "${GHIDRA_SHA256}" ]; then echo "${GHIDRA_SHA256}  /tmp/${GHIDRA_ZIP}" | sha256sum -c -; fi \
    && unzip -q "/tmp/${GHIDRA_ZIP}" -d /opt \
    && mv "/opt/ghidra_${GHIDRA_VERSION}_PUBLIC" "${GHIDRA_INSTALL_DIR}" \
    && chmod +x "${GHIDRA_INSTALL_DIR}/support/analyzeHeadless" \
    && rm -f "/tmp/${GHIDRA_ZIP}"

ENV PATH="${GHIDRA_INSTALL_DIR}/support:${PATH}" \
    JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Ensure full JDK 21 (required by Ghidra Headless), Clang ASan/UBSan runtimes, and Zig 0.13.0
ARG ZIG_VERSION=0.13.0
RUN apt-get update && apt-get install -y --no-install-recommends \
    openjdk-21-jdk-headless \
    libclang-rt-18-dev \
    xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fSL "https://ziglang.org/download/${ZIG_VERSION}/zig-linux-x86_64-${ZIG_VERSION}.tar.xz" -o /tmp/zig.tar.xz \
    && tar -xJf /tmp/zig.tar.xz -C /opt \
    && mv "/opt/zig-linux-x86_64-${ZIG_VERSION}" /opt/zig \
    && rm -f /tmp/zig.tar.xz
ENV PATH="/opt/zig:${PATH}"

# Required by OpenJDK libfontmanager.so used internally by Ghidra Headless
RUN apt-get update && apt-get install -y --no-install-recommends \
    openjdk-21-jdk \
    fontconfig \
    libfreetype6 \
    && rm -rf /var/lib/apt/lists/*

# Create isolated Python virtual environment
ENV VIRTUAL_ENV=/opt/venv
RUN python3 -m venv "${VIRTUAL_ENV}"
ENV PATH="${VIRTUAL_ENV}/bin:${PATH}"

# Install OpenCode CLI for free-tier and OpenCode Zen headless generation
RUN npm install -g opencode-ai && npm cache clean --force

WORKDIR /workspace

# Install Python dependencies first for better Docker layer caching
COPY pyproject.toml ./
COPY dataset_card/README.md ./dataset_card/README.md
COPY src ./src
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e ".[dev]"

COPY prompts ./prompts
COPY configs ./configs
COPY scripts ./scripts
COPY tests ./tests

CMD ["pytest", "tests"]
