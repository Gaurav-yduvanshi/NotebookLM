"""CLI validation tool for the Day 21 evaluation dataset and complex corpus."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from eval.dataset_loader import DEFAULT_DATASET_DIR, validate_dataset_integrity


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Day 21 RAG evaluation dataset, corpus checksums, and chunk grounding."
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Path to eval dataset directory containing corpus_manifest.json and qa_pairs.json",
    )
    parser.add_argument(
        "--dataset-file",
        default="qa_pairs.json",
        help="Evaluation QA pairs JSON filename inside --dataset-dir",
    )
    parser.add_argument(
        "--no-verify-chunks",
        action="store_true",
        help="Skip StructureAwareChunker parent/child quote grounding check",
    )
    parser.add_argument(
        "--min-cases",
        type=int,
        default=100,
        help="Minimum required QA pairs (default: 100)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full validation report as JSON",
    )
    args = parser.parse_args(argv)

    report = validate_dataset_integrity(
        args.dataset_dir,
        dataset_filename=args.dataset_file,
        verify_chunks=not args.no_verify_chunks,
        min_total_cases=args.min_cases,
    )

    if args.json:
        print(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
    else:
        stats = report.statistics
        print(f"Dataset v{report.dataset_version} | Corpus v{report.corpus_version}")
        print(
            f"Documents: {report.document_count} | "
            f"Parents: {report.total_parent_chunks} | Children: {report.total_child_chunks}"
        )
        print(
            f"Total QA Pairs: {stats.total_cases} "
            f"(Answerable: {stats.answerable_cases}, Unanswerable: {stats.unanswerable_cases})"
        )
        print(f"By Language: {stats.by_language}")
        print(f"Answerable by Language: {stats.answerable_by_language}")
        print(f"Unanswerable by Language: {stats.unanswerable_by_language}")
        print(f"By Category: {stats.by_category}")
        print(f"By Difficulty: {stats.by_difficulty}")
        print(
            f"Multi-turn cases: {stats.multi_turn_cases} | "
            f"Scoped filter cases: {stats.scoped_filter_cases}"
        )
        if report.errors:
            print(f"\nFAILED with {len(report.errors)} error(s):")
            for err in report.errors:
                print(f"  - {err}")
        else:
            print("\nVALIDATION PASSED: 100% schema, SHA-256, and chunk grounding integrity.")

    return 0 if report.valid else 1


if __name__ == "__main__":
    sys.exit(main())
