-- =============================================================================
-- PostgreSQL Extension Initialization Script
-- Runs automatically on first container start (postgres-init volume mount)
-- Requires: paradedb/paradedb:latest-pg16 image
-- =============================================================================

-- Core UUID generation
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- pgvector 0.8+ for dense vector similarity search (HNSW, IVFFlat)
CREATE EXTENSION IF NOT EXISTS "vector";

-- ParadeDB pg_search for BM25 full-text search with native filter pushdown
CREATE EXTENSION IF NOT EXISTS "pg_search";

-- Verification query — run after container startup to confirm both extensions loaded
-- SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pg_search');
