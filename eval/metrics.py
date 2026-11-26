"""Grounding, retrieval, citation, faithfulness, and CI gate metrics for Day 22."""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from eval.dataset_loader import normalize_ws, quote_matches
from eval.schema import GoldEvidenceSpan

_CITATION_MARKER_RE = re.compile(r"\[(\d+)\]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_TOKEN_RE = re.compile(r"[\u0900-\u097FA-Za-z0-9_.-]+", re.UNICODE)
_NUMBER_RE = re.compile(r"\d+(?:[.,:/-]\d+)*%?")

_STOP_WORDS = frozenset(
    {
        # English
        "a", "about", "above", "after", "all", "also", "an", "and", "any", "are", "as", "at",
        "be", "because", "been", "before", "being", "between", "both", "but", "by", "can",
        "could", "did", "do", "does", "during", "each", "for", "from", "further", "had", "has",
        "have", "having", "he", "her", "here", "his", "how", "i", "if", "in", "into", "is",
        "it", "its", "more", "most", "no", "not", "of", "on", "only", "or", "other", "our",
        "out", "over", "per", "same", "she", "should", "so", "some", "such", "than", "that",
        "the", "their", "them", "then", "there", "these", "they", "this", "those", "through",
        "to", "too", "under", "until", "up", "very", "was", "we", "were", "what", "when",
        "where", "which", "while", "who", "whom", "why", "will", "with", "would", "you", "your",
        "according", "based", "document", "documents", "notes", "report", "source", "sources",
        "states", "shows", "table",
        # Hindi (Devanagari) & Hinglish function words
        "और", "तथा", "एवं", "या", "कि", "का", "की", "के", "को", "में", "पर", "से", "तक", "है", "हैं",
        "था", "थी", "थे", "हो", "हों", "होगा", "होगी", "होता", "होती", "होते", "गया", "गई", "गए",
        "जाता", "जाती", "जाते", "किया", "किए", "करता", "करती", "करते", "करना", "रहा", "रही", "रहे",
        "यह", "वह", "ये", "वे", "इस", "उस", "इन", "उन", "जिस", "जिसे", "जो", "एक", "दो", "लिए",
        "द्वारा", "अनुसार", "साथ", "बाद", "पहले", "बीच", "सभी", "कोई", "कुछ", "बहुत", "कम", "अधिक",
        "नहीं", "तो", "ही", "भी", "जब", "तब", "यदि", "अगर", "प्रति", "कुल", "सकता", "सकती", "सा",
        "कौन", "कौन-सा", "कौन-सी", "किस", "किन", "कैसे", "क्या", "क्यों",
        "aur", "ki", "ka", "ke", "ko", "mein", "par", "se", "tak", "hai", "hain", "tha", "thi",
        "ho", "hota", "hoti", "hote", "gaya", "gayi", "jata", "jati", "kiya", "karta",
        "karti", "karna", "raha", "rahi", "yeh", "woh", "us", "ek", "liye", "saath",
        "baad", "pehle", "sabhi", "koi", "nahi", "jab", "tab", "agar", "bhi", "kya",
    }
)

_REFUSAL_PHRASES = (
    "do not contain sufficient evidence",
    "does not contain sufficient evidence",
    "do not contain information on this topic",
    "does not contain information on this topic",
    "insufficient evidence to answer",
    "cannot answer this question from the provided sources",
    "not mentioned in the provided sources",
    "not available in the provided sources",
    "no evidence in the provided sources",
    "पर्याप्त प्रमाण नहीं",
    "जानकारी उपलब्ध नहीं",
    "उपलब्ध स्रोतों में इस प्रश्न का उत्तर",
    "स्रोतों में यह जानकारी नहीं",
)

# Bilingual/transliteration equivalence map linking Hindi Devanagari terms and
# English/Hinglish equivalents for cross-lingual lexical & faithfulness checks.
_CROSS_LINGUAL_EQUIV: dict[str, tuple[str, ...]] = {
    "मांडवी": ("mandvi",),
    "मुंद्रा": ("mundra",),
    "वेरावल": ("veraval",),
    "पोरबंदर": ("porbandar",),
    "जामनगर": ("jamnagar",),
    "ओखा": ("okha",),
    "कच्छ": ("kachchh", "kutch"),
    "सौराष्ट्र": ("saurashtra",),
    "गुजरात": ("gujarat",),
    "राजस्थान": ("rajasthan",),
    "बिहार": ("bihar",),
    "मध्य": ("madhya",),
    "प्रदेश": ("pradesh",),
    "उत्तर": ("uttar",),
    "तमिलनाडु": ("tamil", "nadu"),
    "केरल": ("kerala",),
    "गोवा": ("goa",),
    "क्लोराइड": ("chloride",),
    "फ्लोराइड": ("fluoride",),
    "आर्सेनिक": ("arsenic",),
    "नाइट्रेट": ("nitrate", "no3"),
    "लौह": ("iron",),
    "पीएच": ("ph",),
    "बोरॉन": ("boron",),
    "सोडियम": ("sodium", "na-ion"),
    "लिथियम": ("lithium", "lfp", "lifepo4"),
    "बैटरी": ("battery", "bess", "lfp"),
    "सौर": ("solar",),
    "आरओ": ("ro", "swro", "reverse", "osmosis"),
    "डिसैलिनेशन": ("desalination", "ro", "swro"),
    "मेम्ब्रेन": ("membrane",),
    "बैकवॉश": ("backwash",),
    "फॉस्फोरिक": ("phosphoric",),
    "एसिड": ("acid",),
    "टमाटर": ("tomato",),
    "कपास": ("cotton",),
    "गेहूँ": ("wheat",),
    "गन्ना": ("sugarcane",),
    "सिंचाई": ("irrigation", "drip"),
    "नमी": ("moisture", "vwc"),
    "मिट्टी": ("soil",),
    "सब्सीडी": ("subsidy",),
    "सब्सिडी": ("subsidy",),
    "केंद्र": ("center", "central"),
    "राज्य": ("state",),
    "किसान": ("farmer", "kisan"),
    "मिनट": ("minute", "minutes", "min"),
    "घंटे": ("hour", "hours"),
    "दिन": ("day", "days"),
    "सेकंड": ("second", "seconds", "sec", "ms"),
    "मीटर": ("meter", "meters", "m"),
    "प्रेशर": ("pressure", "bar", "tmp"),
    "दबाव": ("pressure", "bar"),
    "तापमान": ("temperature", "celsius"),
    "ऊर्जा": ("energy", "sec", "power"),
    "क्षमता": ("capacity", "mld", "lph"),
    "दक्षता": ("efficiency", "rte"),
    "प्रवाह": ("flux", "flow"),
    "अलर्ट": ("alert", "alerts"),
    "टियर": ("tier", "tier-1", "tier-2"),
    "सेंसर": ("sensor", "sensors"),
    "नेटवर्क": ("network",),
    "अपटाइम": ("uptime",),
    "विलंबता": ("latency",),
    "लेटेंसी": ("latency",),
    "टोकन": ("token", "tokens", "ttft"),
    "मॉडल": ("model",),
    "अस्वीकृति": ("refusal", "refuse"),
    "पीक": ("peak", "peak-shaving"),
    "इन्वर्टर": ("inverter", "inverters"),
    "कटौती": ("curtailment",),
    "बजट": ("budget", "capex"),
    "पंप": ("pump", "pumps"),
    "बोरवेल": ("borewell", "well", "wells"),
    "तालाब": ("pond",),
    "मानसून": ("monsoon",),
    "रखरखाव": ("maintenance", "o&m"),
    "रिकवरी": ("recovery",),
    "प्रोटोकॉल": ("protocol", "sop"),
    "सीमा": ("limit", "threshold"),
    "सत्यापन": ("verification", "verifier"),
    "रिट्रीवल": ("retrieval", "hybrid"),
    "रीरैंकिंग": ("reranking", "reranker"),
    "रीरैंकर": ("reranker",),
    "कैश": ("cache",),
    "सारांश": ("summary", "overview"),
    "निष्कर्ष": ("findings", "summary", "overview"),
    "पारा": ("mercury",),
    "सीसा": ("lead",),
    "धान": ("rice", "paddy"),
    "सरसों": ("mustard",),
    "अर्जुन": ("arjun",),
    "मीरा": ("meera",),
    "प्रिया": ("priya",),
    "कैलकुलेशन": ("calculation",),
    "तुलना": ("comparison", "compare"),
    "अंतर": ("difference", "delta"),
    "पैकेट": ("packet",),
    "लॉस": ("loss",),
    "कोस्टल": ("coastal",),
    "तटीय": ("coastal",),
    "एक्वीफर": ("aquifer",),
    "कुओं": ("well", "wells"),
    "दर्ज": ("recorded", "exhibited"),
    "संयुक्त": ("combined", "fleet"),
    "डिस्ट्रीब्यूटेड": ("distributed",),
    "स्पेसिफिकेशन": ("specification", "spec"),
    "स्पेक": ("spec",),
    "माइक्रोग्रिड": ("microgrid",),
    "ब्रीफिंग": ("briefing",),
    "संध्याकालीन": ("evening",),
    "शेविंग": ("shaving", "peak-shaving"),
    "विंडो": ("window",),
    "रेटिंग": ("rating",),
    "ग्राम": ("gram",),
    "पंचायत": ("panchayat", "panchayats"),
    "पंचायतें": ("panchayat", "panchayats"),
    "सक्रिय": ("active",),
    "प्रभावित": ("affected",),
    "बस्तियाँ": ("habitation", "habitations"),
    "बस्तियों": ("habitation", "habitations"),
    "जीवाणु": ("bacterial", "coliform"),
    "परीक्षण": ("test", "testing"),
    "शत-प्रतिशत": ("100%", "percent"),
    "परिस्थितियों": ("conditions", "events"),
    "लागू": ("apply", "applies", "required"),
    "पार": ("crossed", "cross", "exceeds"),
    "प्री-फिल्टर": ("pre-filter",),
    "बदला": ("changed", "reduced", "interval"),
    "अंतराल": ("interval",),
    "सामुदायिक": ("community",),
    "हार्मोनी": ("harmonic",),
    "फ़िल्टर": ("filter",),
    "वॉटर": ("water",),
    "अवशेष": ("residual",),
    "कार्रवाई": ("action", "acknowledgement"),
    "प्रतिक्रिया": ("response",),
    "मानव": ("human",),
    "अन्य": ("other",),
    "संयंत्र": ("plant", "plants", "unit", "units"),
    "संयंत्रों": ("plant", "plants", "unit", "units"),
    "उत्पादन": ("production", "capacity"),
    "डेटा": ("data", "telemetry"),
    "डैशबोर्ड": ("dashboard",),
    "लक्ष्य": ("target", "targets"),
    "एंड-टू-एंड": ("end-to-end",),
    "जल": ("jal", "water"),
    "जीवन": ("jeevan",),
    "मिशन": ("mission",),
}

# Build symmetric reverse lookup English -> Hindi as well
_SYMMETRIC_EQUIV: dict[str, set[str]] = {}
for k, vals in _CROSS_LINGUAL_EQUIV.items():
    group = {k, *vals}
    for term in group:
        _SYMMETRIC_EQUIV.setdefault(term, set()).update(group - {term})


class RetrievedEvidenceItem(BaseModel):
    """Normalized retrieved/reranked evidence chunk evaluated for Recall@K & MRR."""

    chunk_id: str
    parent_id: str
    doc_id: str
    source_title: str
    text: str
    parent_text: str | None = None
    section_path: str | None = None
    page_number: int | None = None
    timestamp_start: float | None = None
    timestamp_end: float | None = None
    score: float = 0.0
    rank: int = Field(default=1, ge=1)


class CitationRecord(BaseModel):
    """Emitted or verified citation marker attached to a generated answer."""

    marker: int = Field(..., ge=1)
    verified: bool
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    doc_id: str | None = None
    source_id: str | None = None
    page_number: int | None = None
    timestamp_start: float | None = None
    timestamp_end: float | None = None
    quote: str | None = None
    parent_text: str | None = None
    reason: str | None = None


class CaseEvalResult(BaseModel):
    """Per-QA-pair evaluation outcome across retrieval, citation, and faithfulness."""

    case_id: str
    language: Literal["en", "hi", "mixed"]
    category: str
    answerable: bool
    difficulty: str
    rewritten_query: str
    intent: str
    recall_at_k: float | None = None
    doc_recall_at_k: float | None = None
    reciprocal_rank: float | None = None
    citation_precision: float = Field(..., ge=0.0, le=1.0)
    citation_verification_rate: float = Field(..., ge=0.0, le=1.0)
    claim_faithfulness: float = Field(..., ge=0.0, le=1.0)
    supported_claims: int = Field(default=0, ge=0)
    total_claims: int = Field(default=0, ge=0)
    fact_coverage: float | None = None
    refused: bool
    refusal_correct: bool
    hallucinated_forbidden: bool = False
    forbidden_matches: list[str] = Field(default_factory=list)
    retrieval_ms: float = 0.0
    rerank_ms: float = 0.0
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    cost_usd: float = 0.0
    retrieved_doc_ids: list[str] = Field(default_factory=list)
    answer_preview: str = ""
    failure_reasons: list[str] = Field(default_factory=list)


class SliceMetrics(BaseModel):
    """Aggregate benchmark metrics for a dataset slice (overall, language, category)."""

    count: int
    answerable_count: int
    unanswerable_count: int
    recall_at_k: float
    doc_recall_at_k: float
    mrr: float
    citation_precision: float
    citation_verification_rate: float
    claim_faithfulness: float
    fact_coverage: float
    refusal_accuracy: float
    unanswerable_refusal_rate: float
    unanswerable_hallucinations: int


class LatencyMetrics(BaseModel):
    """Aggregate latency and cost telemetry across evaluated queries."""

    mean_retrieval_ms: float
    mean_rerank_ms: float
    mean_ttft_ms: float
    p95_ttft_ms: float
    mean_total_ms: float
    p50_total_ms: float
    p95_total_ms: float
    total_cost_usd: float


class CIGateThresholds(BaseModel):
    """Configurable CI/release gate thresholds (Day 22 defaults: >=85% faithfulness)."""

    min_claim_faithfulness: float = Field(default=0.85, ge=0.0, le=1.0)
    max_unanswerable_hallucinations: int = Field(default=0, ge=0)
    min_recall_at_k: float = Field(default=0.75, ge=0.0, le=1.0)
    min_mrr: float = Field(default=0.65, ge=0.0, le=1.0)
    min_citation_precision: float = Field(default=0.75, ge=0.0, le=1.0)
    max_p95_ttft_ms: float | None = None


class CIGateCheck(BaseModel):
    """Single threshold check result within the Day 22 CI gate."""

    name: str
    passed: bool
    actual: float | int
    threshold: float | int
    comparator: Literal[">=", "<="]


class CIGateReport(BaseModel):
    """Overall CI gate decision and per-criterion breakdown."""

    passed: bool
    checks: list[CIGateCheck]


class EvalSummaryReport(BaseModel):
    """Top-level Day 22 evaluation run report emitted by ``eval/run_eval.py``."""

    dataset_version: str
    dataset_name: str
    backend: str
    top_k: int
    llm_enabled: bool
    llm_judge_enabled: bool
    overall: SliceMetrics
    by_language: dict[str, SliceMetrics]
    by_category: dict[str, SliceMetrics]
    latency: LatencyMetrics
    ci_gate: CIGateReport
    results: list[CaseEvalResult]


def _stem_token(tok: str) -> str:
    """Lightweight morphological normalizer for English & transliterated terms."""
    if not tok.isascii() or len(tok) <= 4 or any(ch.isdigit() for ch in tok):
        return tok
    for suffix, rep in (
        ("ization", "iz"),
        ("isation", "is"),
        ("ication", "ic"),
        ("ation", "at"),
        ("tions", "t"),
        ("tion", "t"),
        ("ies", "y"),
        ("ing", ""),
        ("ated", "at"),
        ("ate", "at"),
        ("ed", ""),
        ("es", ""),
        ("s", ""),
    ):
        if tok.endswith(suffix) and len(tok) - len(suffix) >= 4:
            return tok[: -len(suffix)] + rep
    return tok


def tokenize_multilingual(text: str, *, include_equivalents: bool = False) -> set[str]:
    """Extract normalized Unicode Latin + Devanagari substantive tokens."""
    raw_tokens = _TOKEN_RE.findall(text.lower())
    cleaned: set[str] = set()
    for tok in raw_tokens:
        stripped = tok.strip(".,;:()[]{}\"'`।")
        if not stripped or stripped in _STOP_WORDS:
            continue
        if len(stripped) == 1 and not stripped.isdigit():
            continue

        # Expand hyphenated, slashed, and snake_case compounds
        # (e.g. "Mandvi-W04" -> "mandvi", "w04"; "map_summary" -> "map", "summary")
        candidates = [stripped]
        if any(sep in stripped for sep in ("-", "/", "_")):
            for part in re.split(r"[-/_]+", stripped):
                if part and part not in _STOP_WORDS and (len(part) > 1 or part.isdigit()):
                    candidates.append(part)

        for cand in candidates:
            # Normalize comma-grouped numbers ("3,420" -> "3420") alongside original
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?%?", cand):
                cleaned.add(cand.replace(",", ""))
            cleaned.add(cand)
            stemmed = _stem_token(cand)
            if stemmed != cand:
                cleaned.add(stemmed)
            if include_equivalents:
                for key in (cand, stemmed):
                    if key in _SYMMETRIC_EQUIV:
                        for eq in _SYMMETRIC_EQUIV[key]:
                            cleaned.add(eq)
                            cleaned.add(_stem_token(eq))
    return cleaned


def extract_numeric_anchors(text: str) -> set[str]:
    """Extract normalized numeric/metric values (excluding [1] citation tags)."""
    without_cites = _CITATION_MARKER_RE.sub(" ", text)
    anchors: set[str] = set()
    for match in _NUMBER_RE.findall(without_cites):
        norm = match.replace(",", "").rstrip("%").rstrip(".,:-")
        if not norm:
            continue
        # Normalize floating zeros ("40.0" -> "40") for cross-format comparison
        if re.fullmatch(r"\d+\.\d+", norm):
            try:
                num_val = float(norm)
                if num_val.is_integer():
                    anchors.add(str(int(num_val)))
            except ValueError:
                pass
        anchors.add(norm)
    return anchors


def extract_factual_claims(answer_text: str) -> list[str]:
    """Split generated answer into atomic non-refusal factual sentences/claims."""
    if not answer_text or not answer_text.strip():
        return []
    if is_grounded_refusal(answer_text):
        return []

    raw_parts = _SENTENCE_SPLIT_RE.split(answer_text.strip())
    claims: list[str] = []
    for part in raw_parts:
        clean = _CITATION_MARKER_RE.sub("", part).strip(" -*\t")
        if len(clean) < 8:
            continue
        if is_grounded_refusal(clean):
            continue
        claims.append(clean)
    return claims


def is_grounded_refusal(answer_text: str) -> bool:
    """Return True if ``answer_text`` represents a grounded insufficient-evidence refusal."""
    lowered = normalize_ws(answer_text).lower()
    if not lowered:
        return True
    return any(phrase in lowered for phrase in _REFUSAL_PHRASES)


def matches_gold_span(
    item: RetrievedEvidenceItem,
    gold: GoldEvidenceSpan,
) -> bool:
    """Check whether a retrieved chunk matches a ground-truth evidence span."""
    if item.doc_id != gold.doc_id:
        return False

    # 1. Exact or whitespace-normalized verbatim match in child or parent chunk
    if quote_matches(gold.exact_quote, item.text):
        return True
    if item.parent_text and quote_matches(gold.exact_quote, item.parent_text):
        return True

    # 2. Fallback for live-API ingestion where table/chunk boundaries differ slightly:
    # require matching locator window (when available) + high token/numeric overlap.
    quote_tokens = tokenize_multilingual(gold.exact_quote, include_equivalents=False)
    if not quote_tokens:
        return False

    combined_text = f"{item.text}\n{item.parent_text or ''}"
    item_tokens = tokenize_multilingual(combined_text, include_equivalents=False)
    overlap_ratio = len(quote_tokens & item_tokens) / len(quote_tokens)

    quote_nums = extract_numeric_anchors(gold.exact_quote)
    item_nums = extract_numeric_anchors(combined_text)
    nums_match = not quote_nums or quote_nums.issubset(item_nums)

    if (
        gold.page_number is not None
        and item.page_number is not None
        and item.page_number == gold.page_number
        and overlap_ratio >= 0.65
        and nums_match
    ):
        return True

    if (
        gold.timestamp_start is not None
        and gold.timestamp_end is not None
        and item.timestamp_start is not None
        and item.timestamp_end is not None
    ):
        overlaps_time = (
            item.timestamp_start <= gold.timestamp_end + 1.0
            and item.timestamp_end >= gold.timestamp_start - 1.0
        )
        if overlaps_time and overlap_ratio >= 0.65 and nums_match:
            return True

    return overlap_ratio >= 0.78 and nums_match


def compute_recall_and_mrr(
    retrieved: Sequence[RetrievedEvidenceItem],
    gold_evidence: Sequence[GoldEvidenceSpan],
    *,
    k: int = 8,
) -> tuple[float, float, float]:
    """Compute ``(span_recall_at_k, doc_recall_at_k, reciprocal_rank)`` over top-K."""
    if not gold_evidence:
        return 1.0, 1.0, 1.0

    top_items = list(retrieved[:k])
    if not top_items:
        return 0.0, 0.0, 0.0

    matched_spans = 0
    for gold in gold_evidence:
        if any(matches_gold_span(item, gold) for item in top_items):
            matched_spans += 1

    gold_docs = {g.doc_id for g in gold_evidence}
    retrieved_docs = {item.doc_id for item in top_items}
    doc_recall = len(gold_docs & retrieved_docs) / len(gold_docs)

    rr = 0.0
    for rank_idx, item in enumerate(top_items, start=1):
        if any(matches_gold_span(item, gold) for gold in gold_evidence):
            rr = 1.0 / rank_idx
            break

    return matched_spans / len(gold_evidence), doc_recall, rr


def compute_citation_precision(
    answer_text: str,
    citations: Sequence[CitationRecord],
    gold_evidence: Sequence[GoldEvidenceSpan],
    *,
    answerable: bool,
    refused: bool,
) -> tuple[float, float]:
    """Compute ``(citation_precision, citation_verification_rate)``.

    On unanswerable cases:
      - Clean refusal with zero citations scores ``(1.0, 1.0)``.
      - Any emitted citation on an unanswerable question scores ``(0.0, 0.0)``.

    On answerable cases:
      - Each emitted citation must both pass verification (``verified=True``)
        and point to a document/quote matching ``gold_evidence``.
    """
    markers = [int(m) for m in _CITATION_MARKER_RE.findall(answer_text)]
    if not answerable:
        if refused and not citations and not markers:
            return 1.0, 1.0
        if not citations and not markers:
            return 1.0, 1.0
        return 0.0, 0.0

    if refused:
        return 0.0, 0.0

    if not citations:
        return 0.0, 0.0

    gold_doc_ids = {g.doc_id for g in gold_evidence}
    verified_count = 0
    precise_count = 0

    for cit in citations:
        if cit.verified:
            verified_count += 1
        doc_matches = cit.doc_id in gold_doc_ids if cit.doc_id else False
        quote_text = f"{cit.quote or ''} {cit.parent_text or ''}".strip()
        quote_overlaps_gold = False
        if quote_text and gold_evidence:
            q_tokens = tokenize_multilingual(quote_text, include_equivalents=True)
            for gold in gold_evidence:
                if cit.doc_id and cit.doc_id != gold.doc_id:
                    continue
                if quote_matches(gold.exact_quote, quote_text):
                    quote_overlaps_gold = True
                    break
                g_tokens = tokenize_multilingual(gold.exact_quote, include_equivalents=True)
                if g_tokens and (len(g_tokens & q_tokens) / len(g_tokens)) >= 0.45:
                    quote_overlaps_gold = True
                    break

        if cit.verified and (doc_matches or quote_overlaps_gold):
            precise_count += 1

    total = len(citations)
    return precise_count / total, verified_count / total


def score_claim_support(
    claim: str,
    evidence_texts: Sequence[str],
    *,
    threshold: float = 0.45,
) -> tuple[bool, float]:
    """Evaluate empirical support of one atomic factual claim against evidence texts.

    Checks both language-agnostic numeric/metric fidelity and multilingual
    lexical/cross-lingual concept overlap.
    """
    if not evidence_texts:
        return False, 0.0

    combined_evidence = "\n".join(evidence_texts)
    evidence_nums = extract_numeric_anchors(combined_evidence)
    claim_nums = extract_numeric_anchors(claim)

    # Every explicit number/metric in the claim must appear in retrieved evidence
    # (prevents hallucinated values like -24.0 LUFS or invented percentages).
    if claim_nums:
        matched_nums = claim_nums & evidence_nums
        num_recall = len(matched_nums) / len(claim_nums)
        # Allow multi-hop arithmetic claims ONLY if all individual source operands appear
        # and at most 1 derived value differs, otherwise penalize strongly.
        if num_recall < 1.0 and (len(claim_nums - evidence_nums) > 1 or num_recall < 0.5):
            return False, round(0.35 * num_recall, 4)
    else:
        num_recall = 1.0

    claim_tokens = tokenize_multilingual(claim, include_equivalents=False)
    if not claim_tokens:
        return True, 1.0

    # Expand evidence tokens with symmetric cross-lingual equivalents so Hindi claims
    # grounded in English tables (and vice versa) align accurately.
    evidence_tokens_list = [
        tokenize_multilingual(txt, include_equivalents=True) for txt in evidence_texts
    ]
    union_evidence_tokens = set().union(*evidence_tokens_list)

    best_single_cov = max(
        (len(claim_tokens & ev_toks) / len(claim_tokens) for ev_toks in evidence_tokens_list),
        default=0.0,
    )
    union_cov = len(claim_tokens & union_evidence_tokens) / len(claim_tokens)

    # Weight exact/single-chunk coverage, cross-chunk union coverage, and numeric fidelity
    composite = (0.45 * union_cov) + (0.25 * best_single_cov) + (0.30 * num_recall)
    supported = composite >= threshold and (num_recall >= 0.66)
    return supported, round(min(1.0, composite), 4)


def compute_claim_faithfulness(
    answer_text: str,
    evidence_texts: Sequence[str],
    *,
    answerable: bool,
    refused: bool,
    claim_scores_override: Sequence[bool] | None = None,
) -> tuple[float, int, int]:
    """Compute ``(faithfulness_score, supported_claims, total_claims)``."""
    if not answerable:
        if refused and not extract_factual_claims(answer_text):
            return 1.0, 0, 0
        # Non-refusal on unanswerable question is unfaithful unless overridden
        if claim_scores_override is not None and len(claim_scores_override) > 0:
            sup = sum(1 for ok in claim_scores_override if ok)
            return sup / len(claim_scores_override), sup, len(claim_scores_override)
        return (1.0, 0, 0) if refused else (0.0, 0, 1)

    if refused:
        return 0.0, 0, 1

    claims = extract_factual_claims(answer_text)
    if not claims:
        return 0.0, 0, 0

    if claim_scores_override is not None and len(claim_scores_override) == len(claims):
        supported = sum(1 for ok in claim_scores_override if ok)
        return supported / len(claims), supported, len(claims)

    supported = 0
    for claim in claims:
        ok, _ = score_claim_support(claim, evidence_texts)
        if ok:
            supported += 1
    return supported / len(claims), supported, len(claims)


def compute_fact_coverage(
    answer_text: str,
    required_facts: Sequence[str],
    *,
    refused: bool,
) -> float:
    """Measure proportion of gold ``required_facts`` covered in ``answer_text``."""
    if not required_facts:
        return 1.0
    if refused or not answer_text.strip():
        return 0.0

    ans_tokens = tokenize_multilingual(answer_text, include_equivalents=True)
    ans_nums = extract_numeric_anchors(answer_text)
    covered = 0
    for fact in required_facts:
        f_nums = extract_numeric_anchors(fact)
        if f_nums and not f_nums.issubset(ans_nums):
            continue
        f_tokens = tokenize_multilingual(fact, include_equivalents=False)
        if not f_tokens:
            covered += 1
            continue
        if (len(f_tokens & ans_tokens) / len(f_tokens)) >= 0.5:
            covered += 1
    return covered / len(required_facts)


def evaluate_unanswerable_response(
    answer_text: str,
    *,
    refused: bool,
    citations: Sequence[CitationRecord],
    forbidden_claims: Sequence[str],
) -> tuple[bool, bool, list[str]]:
    """Evaluate unanswerable handling: ``(refusal_correct, hallucinated, forbidden_matches)``."""
    lowered = normalize_ws(answer_text).lower()
    ans_nums = extract_numeric_anchors(answer_text)
    forbidden_matches: list[str] = []

    for claim in forbidden_claims:
        c_norm = normalize_ws(claim).lower()
        if c_norm and c_norm in lowered:
            forbidden_matches.append(claim)
            continue
        c_nums = extract_numeric_anchors(claim)
        c_toks = tokenize_multilingual(claim, include_equivalents=False)
        ans_toks = tokenize_multilingual(answer_text, include_equivalents=True)
        if c_nums and c_nums.issubset(ans_nums) and c_toks and (len(c_toks & ans_toks) / len(c_toks)) >= 0.6:
            forbidden_matches.append(claim)

    effective_refused = refused or is_grounded_refusal(answer_text)
    has_spurious_citations = bool(citations) or bool(_CITATION_MARKER_RE.search(answer_text))
    hallucinated = (not effective_refused) or bool(forbidden_matches) or (
        has_spurious_citations and not effective_refused
    )
    refusal_correct = effective_refused and not forbidden_matches
    return refusal_correct, hallucinated, forbidden_matches


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(float(ordered[lo]), 2)
    frac = idx - lo
    return round(float(ordered[lo] * (1.0 - frac) + ordered[hi] * frac), 2)


def aggregate_slice_metrics(results: Sequence[CaseEvalResult]) -> SliceMetrics:
    """Aggregate per-case results into slice-level metrics."""
    if not results:
        return SliceMetrics(
            count=0,
            answerable_count=0,
            unanswerable_count=0,
            recall_at_k=0.0,
            doc_recall_at_k=0.0,
            mrr=0.0,
            citation_precision=0.0,
            citation_verification_rate=0.0,
            claim_faithfulness=0.0,
            fact_coverage=0.0,
            refusal_accuracy=0.0,
            unanswerable_refusal_rate=0.0,
            unanswerable_hallucinations=0,
        )

    ans = [r for r in results if r.answerable]
    unans = [r for r in results if not r.answerable]

    def _mean(vals: Sequence[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    recalls = [r.recall_at_k for r in ans if r.recall_at_k is not None]
    doc_recalls = [r.doc_recall_at_k for r in ans if r.doc_recall_at_k is not None]
    mrrs = [r.reciprocal_rank for r in ans if r.reciprocal_rank is not None]
    fact_covs = [r.fact_coverage for r in ans if r.fact_coverage is not None]

    # Faithfulness across answerable cases (or all cases if slice is purely unanswerable)
    faith_pool = ans if ans else list(results)
    cit_pool = ans if ans else list(results)

    unans_hallucinations = sum(1 for r in unans if r.hallucinated_forbidden or not r.refusal_correct)
    unans_refusal_rate = (
        round(sum(1 for r in unans if r.refusal_correct) / len(unans), 4) if unans else 1.0
    )

    return SliceMetrics(
        count=len(results),
        answerable_count=len(ans),
        unanswerable_count=len(unans),
        recall_at_k=_mean(recalls),
        doc_recall_at_k=_mean(doc_recalls),
        mrr=_mean(mrrs),
        citation_precision=_mean([r.citation_precision for r in cit_pool]),
        citation_verification_rate=_mean([r.citation_verification_rate for r in cit_pool]),
        claim_faithfulness=_mean([r.claim_faithfulness for r in faith_pool]),
        fact_coverage=_mean(fact_covs),
        refusal_accuracy=_mean([1.0 if r.refusal_correct else 0.0 for r in results]),
        unanswerable_refusal_rate=unans_refusal_rate,
        unanswerable_hallucinations=unans_hallucinations,
    )


def compute_latency_metrics(results: Sequence[CaseEvalResult]) -> LatencyMetrics:
    """Compute mean/p50/p95 latency and total LLM cost across evaluated cases."""
    if not results:
        return LatencyMetrics(
            mean_retrieval_ms=0.0,
            mean_rerank_ms=0.0,
            mean_ttft_ms=0.0,
            p95_ttft_ms=0.0,
            mean_total_ms=0.0,
            p50_total_ms=0.0,
            p95_total_ms=0.0,
            total_cost_usd=0.0,
        )

    ret = [r.retrieval_ms for r in results]
    rer = [r.rerank_ms for r in results]
    ttft = [r.ttft_ms for r in results]
    tot = [r.total_ms for r in results]

    return LatencyMetrics(
        mean_retrieval_ms=round(sum(ret) / len(ret), 2),
        mean_rerank_ms=round(sum(rer) / len(rer), 2),
        mean_ttft_ms=round(sum(ttft) / len(ttft), 2),
        p95_ttft_ms=_percentile(ttft, 0.95),
        mean_total_ms=round(sum(tot) / len(tot), 2),
        p50_total_ms=_percentile(tot, 0.50),
        p95_total_ms=_percentile(tot, 0.95),
        total_cost_usd=round(sum(r.cost_usd for r in results), 6),
    )


def evaluate_ci_gate(
    overall: SliceMetrics,
    latency: LatencyMetrics,
    thresholds: CIGateThresholds,
) -> CIGateReport:
    """Evaluate Day 22 CI/release gates (>=85% faithfulness, 0 unanswerable hallucinations)."""
    checks: list[CIGateCheck] = [
        CIGateCheck(
            name="claim_faithfulness",
            passed=overall.claim_faithfulness >= thresholds.min_claim_faithfulness,
            actual=overall.claim_faithfulness,
            threshold=thresholds.min_claim_faithfulness,
            comparator=">=",
        ),
        CIGateCheck(
            name="unanswerable_hallucinations",
            passed=overall.unanswerable_hallucinations <= thresholds.max_unanswerable_hallucinations,
            actual=overall.unanswerable_hallucinations,
            threshold=thresholds.max_unanswerable_hallucinations,
            comparator="<=",
        ),
        CIGateCheck(
            name="recall_at_k",
            passed=overall.recall_at_k >= thresholds.min_recall_at_k,
            actual=overall.recall_at_k,
            threshold=thresholds.min_recall_at_k,
            comparator=">=",
        ),
        CIGateCheck(
            name="mrr",
            passed=overall.mrr >= thresholds.min_mrr,
            actual=overall.mrr,
            threshold=thresholds.min_mrr,
            comparator=">=",
        ),
        CIGateCheck(
            name="citation_precision",
            passed=overall.citation_precision >= thresholds.min_citation_precision,
            actual=overall.citation_precision,
            threshold=thresholds.min_citation_precision,
            comparator=">=",
        ),
    ]
    if thresholds.max_p95_ttft_ms is not None:
        checks.append(
            CIGateCheck(
                name="p95_ttft_ms",
                passed=latency.p95_ttft_ms <= thresholds.max_p95_ttft_ms,
                actual=latency.p95_ttft_ms,
                threshold=thresholds.max_p95_ttft_ms,
                comparator="<=",
            )
        )
    return CIGateReport(passed=all(c.passed for c in checks), checks=checks)


def build_summary_report(
    *,
    dataset_version: str,
    dataset_name: str,
    backend: str,
    top_k: int,
    llm_enabled: bool,
    llm_judge_enabled: bool,
    results: Sequence[CaseEvalResult],
    thresholds: CIGateThresholds | None = None,
) -> EvalSummaryReport:
    """Assemble full slice-by-slice summary and CI gate decision."""
    effective_thresholds = thresholds or CIGateThresholds()
    overall = aggregate_slice_metrics(results)
    latency = compute_latency_metrics(results)
    ci_gate = evaluate_ci_gate(overall, latency, effective_thresholds)

    by_language: dict[str, SliceMetrics] = {}
    for lang in sorted({r.language for r in results}):
        by_language[lang] = aggregate_slice_metrics([r for r in results if r.language == lang])

    by_category: dict[str, SliceMetrics] = {}
    for cat in sorted({r.category for r in results}):
        by_category[cat] = aggregate_slice_metrics([r for r in results if r.category == cat])

    return EvalSummaryReport(
        dataset_version=dataset_version,
        dataset_name=dataset_name,
        backend=backend,
        top_k=top_k,
        llm_enabled=llm_enabled,
        llm_judge_enabled=llm_judge_enabled,
        overall=overall,
        by_language=by_language,
        by_category=by_category,
        latency=latency,
        ci_gate=ci_gate,
        results=list(results),
    )


def format_console_summary(report: EvalSummaryReport) -> str:
    """Render human-readable table summarizing overall, slice, and CI gate results."""
    o = report.overall
    lat = report.latency
    lines = [
        f"=== Day 22 RAG Evaluation Report ({report.dataset_name} v{report.dataset_version}) ===",
        f"Backend: {report.backend} | Top-K: {report.top_k} | LLM: {report.llm_enabled} | Judge: {report.llm_judge_enabled}",
        (
            f"Cases: {o.count} (Answerable: {o.answerable_count}, Unanswerable: {o.unanswerable_count})"
        ),
        (
            f"Overall -> Recall@{report.top_k}: {o.recall_at_k:.1%} | DocRecall@{report.top_k}: {o.doc_recall_at_k:.1%} | "
            f"MRR: {o.mrr:.4f} | Citation Precision: {o.citation_precision:.1%} | "
            f"Claim Faithfulness: {o.claim_faithfulness:.1%} | Fact Coverage: {o.fact_coverage:.1%}"
        ),
        (
            f"Unanswerable -> Refusal Rate: {o.unanswerable_refusal_rate:.1%} | "
            f"Hallucinations: {o.unanswerable_hallucinations}"
        ),
        (
            f"Latency -> Retrieval: {lat.mean_retrieval_ms:.1f}ms | Rerank: {lat.mean_rerank_ms:.1f}ms | "
            f"Mean TTFT: {lat.mean_ttft_ms:.1f}ms (p95 {lat.p95_ttft_ms:.1f}ms) | "
            f"Total p50/p95: {lat.p50_total_ms:.1f}/{lat.p95_total_ms:.1f}ms | Cost: ${lat.total_cost_usd:.4f}"
        ),
        "\nBy Language:",
    ]
    for lang, sm in report.by_language.items():
        lines.append(
            f"  - {lang:<6} (n={sm.count:>3}, ans={sm.answerable_count:>2}, unans={sm.unanswerable_count:>2}): "
            f"Recall@{report.top_k}={sm.recall_at_k:.1%}, MRR={sm.mrr:.3f}, "
            f"CitPrec={sm.citation_precision:.1%}, Faith={sm.claim_faithfulness:.1%}, "
            f"UnansHalluc={sm.unanswerable_hallucinations}"
        )
    lines.append("\nCI Release Gate:")
    for chk in report.ci_gate.checks:
        badge = "PASS" if chk.passed else "FAIL"
        lines.append(f"  [{badge}] {chk.name}: {chk.actual} {chk.comparator} {chk.threshold}")
    lines.append(f"\nGATE STATUS: {'PASSED' if report.ci_gate.passed else 'FAILED'}")
    return "\n".join(lines)


def serialize_report_json(report: EvalSummaryReport) -> dict[str, Any]:
    """Return JSON-serializable dict representation of ``EvalSummaryReport``."""
    return report.model_dump()
