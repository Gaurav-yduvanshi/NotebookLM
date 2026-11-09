"""
worker/tests/test_chunker.py
============================
Tests for single-pass structure-aware parent-child chunker.
"""
from __future__ import annotations

import hashlib
import pytest

from worker.ingestion.chunker import (
    ChildChunkData,
    ParentChunkData,
    StructureAwareChunker,
    split_into_sentences,
)
from worker.ingestion.models import Block


def test_split_into_sentences_preserves_abbreviations() -> None:
    """Ensure sentence splitting does not split on common abbreviations like e.g., i.e., Dr."""
    text = "We evaluate our method on several benchmarks, e.g., SQuAD and HotpotQA. Dr. Smith supervised the trials. Results showed significant gains!"
    sentences = split_into_sentences(text)
    assert len(sentences) == 3
    assert "e.g., SQuAD and HotpotQA." in sentences[0]
    assert "Dr. Smith supervised the trials." in sentences[1]
    assert "Results showed significant gains!" in sentences[2]


def test_chunker_parent_grouping_and_ordinals() -> None:
    """Verify blocks sharing heading_path are grouped into parent chunks with sequential ordinals."""
    blocks = [
        Block(
            text=f"Introductory paragraph {i} explaining core principles of attention mechanisms.",
            kind="paragraph",
            heading_path=["Chapter 1", "Section A"],
            page=1,
            bbox=(0.1, 0.1 * i, 0.9, 0.1 * i + 0.08),
        )
        for i in range(1, 10)
    ]

    chunker = StructureAwareChunker(min_parent_tokens=30, max_parent_tokens=60)
    parents, children = chunker.chunk(blocks, source_title="Attention Paper")

    assert len(parents) >= 2
    # Check parent ordinals are sequential starting from 0
    for idx, p in enumerate(parents):
        assert p.ordinal == idx
        assert p.section_path == "Chapter 1 > Section A"
        assert p.page_start == 1
        assert p.page_end == 1

    # Check child ordinals are sequential starting from 0
    for idx, c in enumerate(children):
        assert c.ordinal == idx


def test_heading_never_orphaned() -> None:
    """A parent chunk must never orphan a section heading from its introductory paragraph."""
    # Create blocks where a heading arrives near the parent token budget limit
    blocks = [
        Block(
            text="Block 1 with substantial context to fill up the token budget of the first parent chunk.",
            kind="paragraph",
            heading_path=["Introduction"],
            page=1,
        ),
        Block(
            text="2. Core Methodology",
            kind="heading",
            heading_path=["Core Methodology"],
            page=1,
        ),
        Block(
            text="The core methodology relies on dual-encoder representations with contrastive loss.",
            kind="paragraph",
            heading_path=["Core Methodology"],
            page=1,
        ),
    ]

    # Small parent token budget so block 1 triggers a boundary
    chunker = StructureAwareChunker(min_parent_tokens=10, max_parent_tokens=25)
    parents, children = chunker.chunk(blocks, source_title="Methodology Doc")

    # Verify that the heading '2. Core Methodology' is kept together with its paragraph
    # and not left isolated at the end of parent 0
    for p in parents:
        lines = [b.text for b in p.blocks]
        if "2. Core Methodology" in lines:
            # Must also contain the introductory paragraph
            assert any("core methodology relies" in text for text in lines)


def test_clean_text_vs_contextualized_embedding_input() -> None:
    """Verify child chunk clean text storage, section_path, and contextualized embedding input."""
    blocks = [
        Block(
            text="Supervised fine-tuning aligns pre-trained models with user instructions.",
            kind="paragraph",
            heading_path=["Alignment", "RLHF"],
            page=2,
            bbox=(0.1, 0.2, 0.8, 0.35),
        ),
    ]

    chunker = StructureAwareChunker(
        min_parent_tokens=5,
        max_parent_tokens=100,
        min_child_tokens=5,
        max_child_tokens=50,
        embedding_model_id="BAAI/bge-m3",
    )
    parents, children = chunker.chunk(blocks, source_title="InstructGPT Report")

    assert len(children) == 1
    child = children[0]

    # 1. Clean Text Invariant: unmodified source text
    assert child.text == "Supervised fine-tuning aligns pre-trained models with user instructions."
    assert child.section_path == "Alignment > RLHF"

    # 2. Contextualized Embedding Input Invariant:
    # f"[Document: {source_title} | Section: {section_path}] {child.text}"
    expected_input = "[Document: InstructGPT Report | Section: Alignment > RLHF] Supervised fine-tuning aligns pre-trained models with user instructions."
    assert child.embedding_input == expected_input

    # 3. Deterministic chunk_hash Invariant:
    # sha256("{embedding_model_id}:{embedding_input}")
    expected_hash = hashlib.sha256(f"BAAI/bge-m3:{expected_input}".encode()).hexdigest()
    assert child.chunk_hash == expected_hash

    # 4. Bounding box propagation
    assert len(child.bboxes) == 1
    assert child.bboxes[0] == {"page": 2, "rect": [0.1, 0.2, 0.8, 0.35]}
    assert child.page_number == 2


def test_sliding_sentence_overlap() -> None:
    """Verify 15% sliding sentence overlap across child chunks."""
    sentences = [
        f"Sentence number {i} detailing historical progress."
        for i in range(1, 15)
    ]
    full_text = " ".join(sentences)

    blocks = [
        Block(
            text=full_text,
            kind="paragraph",
            heading_path=["History"],
            page=1,
            bbox=(0.1, 0.1, 0.9, 0.8),
        )
    ]

    chunker = StructureAwareChunker(
        min_parent_tokens=50,
        max_parent_tokens=200,
        min_child_tokens=15,
        max_child_tokens=25,
        overlap_ratio=0.15,
    )
    parents, children = chunker.chunk(blocks, source_title="History of Science")

    assert len(children) > 1
    # Check that consecutive children have overlapping sentences
    for i in range(len(children) - 1):
        c1_text = children[i].text
        c2_text = children[i + 1].text
        c1_sentences = set(split_into_sentences(c1_text))
        c2_sentences = set(split_into_sentences(c2_text))
        overlap = c1_sentences.intersection(c2_sentences)
        assert len(overlap) >= 1, f"Child {i} and {i+1} must share overlapping sentences"


def test_chunker_propagates_media_timestamps() -> None:
    """Verify child chunks aggregate second-level timestamp locators from transcript blocks."""
    blocks = [
        Block(
            text="Welcome to the lecture on deep learning architectures.",
            kind="transcript",
            heading_path=["YouTube: Lecture 1"],
            time_span=(0.0, 15.5),
        ),
        Block(
            text="In this section, we examine the evolution of transformers.",
            kind="transcript",
            heading_path=["YouTube: Lecture 1"],
            time_span=(15.5, 38.2),
        ),
        Block(
            text="Notice how self-attention scales quadratically with sequence length.",
            kind="transcript",
            heading_path=["YouTube: Lecture 1"],
            time_span=(38.2, 59.0),
        ),
    ]

    chunker = StructureAwareChunker(min_parent_tokens=20, max_parent_tokens=100)
    parents, children = chunker.chunk(blocks, source_title="Lecture 1")

    assert len(children) >= 1
    child = children[0]
    assert child.timestamp_start == 0.0
    assert child.timestamp_end is not None
    assert child.timestamp_end >= 38.0
    child_dict = child.to_dict()
    assert child_dict["timestamp_start"] == 0.0
    assert child_dict["timestamp_end"] == child.timestamp_end


