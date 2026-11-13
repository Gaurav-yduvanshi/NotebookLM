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

# Drop privileges and exec the CMD
exec gosu workeruser "$@"
