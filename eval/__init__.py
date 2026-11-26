"""Evaluation package for Day 21+ RAG dataset, corpus loaders, and validation."""
from __future__ import annotations

from eval.schema import (
    ConversationTurn,
    CorpusManifest,
    DatasetLanguage,
    DatasetStatistics,
    DatasetValidationReport,
    DifficultyLevel,
    DocumentSourceSpec,
    EvalDataset,
    GoldEvidenceSpan,
    QACategory,
    QAEvalCase,
    SourceFormatType,
)

__all__ = [
    "ConversationTurn",
    "CorpusManifest",
    "DatasetLanguage",
    "DatasetStatistics",
    "DatasetValidationReport",
    "DifficultyLevel",
    "DocumentSourceSpec",
    "EvalDataset",
    "GoldEvidenceSpan",
    "QACategory",
    "QAEvalCase",
    "SourceFormatType",
]
