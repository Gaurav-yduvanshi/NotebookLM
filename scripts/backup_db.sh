#!/usr/bin/env bash
# =============================================================================
# scripts/backup_db.sh — ParadeDB PostgreSQL 16 logical backup & verification
#
# Creates a compressed custom-format dump (`pg_dump -Fc`), computes a SHA-256
# checksum, verifies archive integrity with `pg_restore --list`, and optionally
# uploads the artifact to an S3/MinIO cold-storage bucket.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${REPO_ROOT}/backups"
VERIFY=false
UPLOAD_S3=false
CONTAINER_NAME="${DB_CONTAINER_NAME:-notebook-db}"
DB_NAME="${POSTGRES_DB:-notebooklm}"
DB_USER="${POSTGRES_USER:-postgres}"
BACKUP_BUCKET="${S3_BUCKET_BACKUPS:-notebook-backups}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Options:
  --output-dir DIR   Directory for dump files (default: ./backups)
  --verify           Verify SHA-256 checksum and archive TOC via pg_restore --list
  --upload-s3        Upload dump and checksum to MinIO/S3 bucket (${BACKUP_BUCKET})
  -h, --help         Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output-dir)
      BACKUP_DIR="$2"
      shift 2
      ;;
    --verify)
      VERIFY=true
      shift
      ;;
    --upload-s3)
      UPLOAD_S3=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

mkdir -p "${BACKUP_DIR}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DUMP_PATH="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.dump"
SHA_PATH="${DUMP_PATH}.sha256"

echo "[backup_db] Dumping ${DB_NAME} from container '${CONTAINER_NAME}' -> ${DUMP_PATH}"
docker exec "${CONTAINER_NAME}" pg_dump -U "${DB_USER}" -d "${DB_NAME}" -Fc --no-owner > "${DUMP_PATH}"

sha256sum "${DUMP_PATH}" > "${SHA_PATH}"
echo "[backup_db] Checksum written -> ${SHA_PATH}"

if [[ "${VERIFY}" == "true" ]]; then
  sha256sum -c "${SHA_PATH}"
  if command -v pg_restore >/dev/null 2>&1; then
    pg_restore --list "${DUMP_PATH}" >/dev/null
  else
    docker exec -i "${CONTAINER_NAME}" pg_restore --list < "${DUMP_PATH}" >/dev/null
  fi
  echo "[backup_db] Archive integrity verified (pg_restore --list OK)"
fi

if [[ "${UPLOAD_S3}" == "true" ]]; then
  PYTHON_BIN="${REPO_ROOT}/.venv/bin/python"
  if [[ ! -x "${PYTHON_BIN}" ]]; then
    PYTHON_BIN="python3"
  fi
  PYTHONPATH="${REPO_ROOT}/apps/api" "${PYTHON_BIN}" - "${DUMP_PATH}" "${SHA_PATH}" "${BACKUP_BUCKET}" <<'PYEOF'
import sys
from pathlib import Path
from app.services.storage_service import storage_service

dump_path = Path(sys.argv[1])
sha_path = Path(sys.argv[2])
bucket = sys.argv[3]
storage_service.put_bytes(f"db/{dump_path.name}", dump_path.read_bytes(), "application/octet-stream", bucket=bucket)
storage_service.put_bytes(f"db/{sha_path.name}", sha_path.read_bytes(), "text/plain", bucket=bucket)
print(f"[backup_db] Uploaded to bucket '{bucket}': db/{dump_path.name}")
PYEOF
fi

echo "[backup_db] Completed: ${DUMP_PATH}"
