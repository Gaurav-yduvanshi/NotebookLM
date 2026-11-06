"""
worker/tests/conftest.py
========================
Worker test fixtures sharing SQLite in-memory DB and test isolation from apps/api.
"""
from __future__ import annotations

pytest_plugins = ["apps.api.tests.conftest"]

