#!/bin/sh
# Fix ownership of mounted volumes that Docker creates as root.
# This script runs as root, fixes permissions, then drops to workeruser.
set -e

# Fix HuggingFace cache directory ownership
if [ -d "/home/workeruser/.cache" ]; then
    chown -R workeruser:workeruser /home/workeruser/.cache
fi

# Fix PaddleOCR cache directory ownership (worker-ml only)
if [ -d "/home/workeruser/.paddleocr" ]; then
    chown -R workeruser:workeruser /home/workeruser/.paddleocr
fi

# Prepare Prometheus multiprocess directory cleanly on worker boot
if [ -n "${PROMETHEUS_MULTIPROC_DIR:-}" ]; then
    mkdir -p "${PROMETHEUS_MULTIPROC_DIR}"
    rm -f "${PROMETHEUS_MULTIPROC_DIR}"/*.db 2>/dev/null || true
    chown -R workeruser:workeruser "${PROMETHEUS_MULTIPROC_DIR}"
fi

# Drop privileges and exec the CMD
exec gosu workeruser "$@"
