"""Pydantic v2 schemas for the Day 21 multilingual & unanswerable RAG eval dataset."""
from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import BaseModel, Field, model_validator

DatasetLanguage = Literal["en", "hi", "mixed"]
SourceFormatType = Literal["pdf", "html", "markdown", "pptx", "transcript"]
DifficultyLevel = Literal["medium", "hard", "adversarial"]
UnanswerableReason = Literal[
    "out_of_corpus",
    "false_premise",
    "near_miss_entity",
    "temporal_gap",
]
QACategory = Literal[
    "single_hop",
    "multi_hop",
    "table_reasoning",
    "temporal_media",
    "cross_document",
    "overview",
    "cross_lingual",
    "code_switched",
    "unanswerable_ood",
    "unanswerable_false_premise",
    "unanswerable_near_miss",
    "unanswerable_temporal_mismatch",
]


class DocumentSourceSpec(BaseModel):
    """Metadata and integrity manifest entry for a single evaluation source document."""

    doc_id: str = Field(..., min_length=3, max_length=64)
    title: str = Field(..., min_length=3)
    source_type: SourceFormatType
    relative_path: str = Field(..., min_length=3)
    language: DatasetLanguage
    domain: str = Field(..., min_length=2)
    notebook_group: str = Field(..., min_length=2)
    unit_count: int = Field(..., ge=1)
    word_count: int = Field(..., ge=1)
    token_count: int = Field(..., ge=1)
    sha256: str = Field(..., pattern=r"^[a-f0-9]{64}$")
    complexity_features: list[str] = Field(default_factory=list)


class CorpusManifest(BaseModel):
    """Manifest describing all complex source documents in the evaluation corpus."""

    version: str
    description: str
    documents: list[DocumentSourceSpec] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_unique_docs(self) -> CorpusManifest:
        doc_ids = [doc.doc_id for doc in self.documents]
        if len(doc_ids) != len(set(doc_ids)):
            raise ValueError("Duplicate doc_id found in CorpusManifest")
        rel_paths = [doc.relative_path for doc in self.documents]
        if len(rel_paths) != len(set(rel_paths)):
            raise ValueError("Duplicate relative_path found in CorpusManifest")
        return self

    def get_document(self, doc_id: str) -> DocumentSourceSpec:
        for doc in self.documents:
            if doc.doc_id == doc_id:
                return doc
        raise KeyError(f"Unknown doc_id: {doc_id}")


class ConversationTurn(BaseModel):
    """Prior conversation message for multi-turn anaphora/follow-up QA pairs."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)


class GoldEvidenceSpan(BaseModel):
    """Ground-truth locator and verbatim supporting quote inside a corpus document."""

    doc_id: str = Field(..., min_length=3)
    section_path: str = Field(..., min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, gt=0)
    timestamp_start: float | None = Field(default=None, ge=0.0)
    timestamp_end: float | None = Field(default=None, gt=0.0)
    exact_quote: str = Field(..., min_length=8)
    supporting_facts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_spans(self) -> GoldEvidenceSpan:
        if (
            self.char_start is not None
            and self.char_end is not None
            and self.char_end <= self.char_start
        ):
            raise ValueError("char_end must be greater than char_start")
        if (
            self.timestamp_start is not None
            and self.timestamp_end is not None
            and self.timestamp_end <= self.timestamp_start
        ):
            raise ValueError("timestamp_end must be greater than timestamp_start")
        return self


class QAEvalCase(BaseModel):
    """Single evaluation QA test case covering retrieval, citation, and faithfulness."""

    id: str = Field(..., pattern=r"^eval-[a-z]+-\d{3}$")
    language: DatasetLanguage
    answerable: bool
    category: QACategory
    difficulty: DifficultyLevel
    notebook_group: str = Field(..., min_length=2)
    source_ids_filter: list[str] | None = None
    conversation_history: list[ConversationTurn] = Field(default_factory=list)
    question: str = Field(..., min_length=8)
    expected_answer: str = Field(..., min_length=8)
    expected_refusal: bool
    unanswerable_reason: UnanswerableReason | None = None
    distractor_doc_ids: list[str] = Field(default_factory=list)
    required_facts: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)
    gold_evidence: list[GoldEvidenceSpan] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_case_invariants(self) -> QAEvalCase:
        is_unanswerable_cat = self.category.startswith("unanswerable_")
        if self.answerable:
            if self.expected_refusal:
                raise ValueError(f"{self.id}: answerable case cannot set expected_refusal=True")
            if self.unanswerable_reason is not None:
                raise ValueError(f"{self.id}: answerable case must not set unanswerable_reason")
            if is_unanswerable_cat:
                raise ValueError(f"{self.id}: answerable case cannot use category={self.category}")
            if not self.gold_evidence:
                raise ValueError(f"{self.id}: answerable case requires >= 1 gold_evidence span")
            if not self.required_facts:
                raise ValueError(f"{self.id}: answerable case requires >= 1 required_facts item")
        else:
            if not self.expected_refusal:
                raise ValueError(f"{self.id}: unanswerable case must set expected_refusal=True")
            if self.unanswerable_reason is None:
                raise ValueError(f"{self.id}: unanswerable case requires unanswerable_reason")
            if not is_unanswerable_cat:
                raise ValueError(
                    f"{self.id}: unanswerable case must use an unanswerable_* category"
                )
            if self.gold_evidence:
                raise ValueError(f"{self.id}: unanswerable case must have empty gold_evidence")
            if self.required_facts:
                raise ValueError(f"{self.id}: unanswerable case must have empty required_facts")
            if not self.forbidden_claims:
                raise ValueError(
                    f"{self.id}: unanswerable case requires >= 1 forbidden_claims item"
                )

        if self.category == "cross_document":
            distinct_docs = {ev.doc_id for ev in self.gold_evidence}
            if len(distinct_docs) < 2:
                raise ValueError(
                    f"{self.id}: cross_document case must reference >= 2 distinct documents"
                )

        if self.category == "multi_hop" and self.answerable and len(self.gold_evidence) < 2:
            raise ValueError(
                f"{self.id}: multi_hop case must reference >= 2 gold_evidence spans"
            )

        if self.source_ids_filter is not None and self.answerable:
            allowed = set(self.source_ids_filter)
            for ev in self.gold_evidence:
                if ev.doc_id not in allowed:
                    raise ValueError(
                        f"{self.id}: gold_evidence doc_id={ev.doc_id!r} "
                        f"not in source_ids_filter={sorted(allowed)}"
                    )

        return self


class DatasetStatistics(BaseModel):
    """Aggregate distribution metrics across an EvalDataset."""

    total_cases: int
    answerable_cases: int
    unanswerable_cases: int
    by_language: dict[str, int]
    answerable_by_language: dict[str, int]
    unanswerable_by_language: dict[str, int]
    by_category: dict[str, int]
    by_difficulty: dict[str, int]
    by_document_citations: dict[str, int]
    multi_turn_cases: int
    scoped_filter_cases: int


class DatasetValidationReport(BaseModel):
    """Structured output returned by `validate_dataset_integrity`."""

    valid: bool
    dataset_version: str
    corpus_version: str
    document_count: int
    total_parent_chunks: int
    total_child_chunks: int
    statistics: DatasetStatistics
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EvalDataset(BaseModel):
    """Top-level evaluation dataset container."""

    version: str
    name: str
    description: str
    corpus_manifest: str = "corpus_manifest.json"
    cases: list[QAEvalCase] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_uniqueness(self) -> EvalDataset:
        ids = [case.id for case in self.cases]
        if len(ids) != len(set(ids)):
            dups = [cid for cid, count in Counter(ids).items() if count > 1]
            raise ValueError(f"Duplicate QA case IDs: {dups}")

        normalized_questions = [" ".join(case.question.lower().split()) for case in self.cases]
        if len(normalized_questions) != len(set(normalized_questions)):
            dups = [q for q, count in Counter(normalized_questions).items() if count > 1]
            raise ValueError(f"Duplicate QA questions detected: {dups}")
        return self

    def compute_statistics(self) -> DatasetStatistics:
        by_lang = Counter(c.language for c in self.cases)
        ans_by_lang = Counter(c.language for c in self.cases if c.answerable)
        unans_by_lang = Counter(c.language for c in self.cases if not c.answerable)
        by_cat = Counter(c.category for c in self.cases)
        by_diff = Counter(c.difficulty for c in self.cases)
        by_doc: Counter[str] = Counter()
        for c in self.cases:
            for ev in c.gold_evidence:
                by_doc[ev.doc_id] += 1

        return DatasetStatistics(
            total_cases=len(self.cases),
            answerable_cases=sum(1 for c in self.cases if c.answerable),
            unanswerable_cases=sum(1 for c in self.cases if not c.answerable),
            by_language=dict(sorted(by_lang.items())),
            answerable_by_language=dict(sorted(ans_by_lang.items())),
            unanswerable_by_language=dict(sorted(unans_by_lang.items())),
            by_category=dict(sorted(by_cat.items())),
            by_difficulty=dict(sorted(by_diff.items())),
            by_document_citations=dict(sorted(by_doc.items())),
            multi_turn_cases=sum(1 for c in self.cases if c.conversation_history),
            scoped_filter_cases=sum(1 for c in self.cases if c.source_ids_filter is not None),
        )
