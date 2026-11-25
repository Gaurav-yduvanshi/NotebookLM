"""
worker/tests/test_reducers.py
=============================
Unit tests for Executive Summary and FAQ Pydantic reducers and Celery worker task.
Verifies schema compliance, prompt construction, JSON code fence stripping,
extractive fallback on LLM failure, and task status state transitions.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock
import uuid
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.gateway import LLMResponse, TokenUsage
from app.models.orm import Artifact, Notebook, ParentChunk, Source, User
from worker.studio.reducers import (
    ExecutiveSummaryArtifact,
    ExecutiveSummaryReducer,
    FAQArtifact,
    FAQReducer,
    StudyGuideArtifact,
    StudyGuideReducer,
    TimelineArtifact,
    TimelineReducer,
    _clean_json_text,
)
from worker.tasks.studio_tasks import _async_generate_studio_artifact


# ── Sample Fixture Data ───────────────────────────────────────────────────────

SAMPLE_MAP_SUMMARY_1 = {
    "title": "Raft Consensus Protocol",
    "thesis": "Raft provides an understandable consensus algorithm equivalent to Paxos in fault-tolerance and performance.",
    "themes": ["Leader Election", "Log Replication", "Safety Invariants"],
    "entities": ["Raft", "Paxos", "RPC", "State Machine"],
    "key_points": [
        "Raft decomposes consensus into leader election, log replication, and safety.",
        "A leader is elected via randomized election timeouts to prevent split votes.",
        "Logs only flow unidirectionally from the leader to follower nodes.",
    ],
    "summary": "Raft achieves consensus by electing a distinguished leader who manages log replication across follower nodes.",
    "token_count": 350,
    "total_chunks": 12,
}

SAMPLE_MAP_SUMMARY_2 = {
    "title": "Chubby Distributed Lock Service",
    "thesis": "Chubby provides coarse-grained distributed locking and low-volume storage for loosely-coupled distributed systems.",
    "themes": ["Distributed Locking", "Paxos Consensus", "Caching & Sessions"],
    "entities": ["Chubby", "Google", "Paxos", "KeepAlive"],
    "key_points": [
        "Chubby uses Paxos to elect an active master replica across five servers.",
        "Clients acquire coarse-grained advisory locks with keepalive heartbeats.",
        "Aggressive client-side caching minimizes read traffic on the Chubby master.",
    ],
    "summary": "Chubby implements distributed lock management using Paxos to coordinate services across large-scale clusters.",
    "token_count": 380,
    "total_chunks": 15,
}


def make_mock_gateway(response_text: str) -> MagicMock:
    """Helper to produce a mock LLMGateway returning fixed text."""
    gw = MagicMock()
    mock_resp = LLMResponse(
        text=response_text,
        provider="nvidia",
        model="test-model",
        usage=TokenUsage(
            input_tokens=500,
            output_tokens=300,
            total_tokens=800,
            cost_usd=0.001,
            estimated_tokens=False,
            pricing_known=True,
        ),
    )
    gw.complete = AsyncMock(return_value=mock_resp)
    return gw


# ── Clean JSON Helper Tests ───────────────────────────────────────────────────

def test_clean_json_text_strips_markdown_fences():
    raw = "```json\n{\"title\": \"Executive Summary\"}\n```"
    assert _clean_json_text(raw) == '{"title": "Executive Summary"}'

    raw_extra = "Here is your summary:\n```json\n{\"title\": \"Test\"}\n```\nHope this helps!"
    assert _clean_json_text(raw_extra) == '{"title": "Test"}'


# ── Executive Summary Reducer Tests ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_executive_summary_reducer_success():
    sources = [
        {"id": "src-1", "title": "Raft Consensus Protocol", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    llm_payload = {
        "title": "Synthesized Analysis of Distributed Consensus & Locking",
        "executive_overview": (
            "Distributed consensus and coordinated locking are fundamental pillars of modern cloud infrastructure. "
            "While Raft prioritizes comprehensible state machine replication, Chubby builds upon Paxos to offer "
            "resilient coarse-grained locks and metadata storage for loosely-coupled distributed applications."
        ),
        "key_takeaways": [
            "Raft streamlines consensus via single-leader log replication.",
            "Chubby provides coarse-grained advisory locking backed by five Paxos replicas.",
            "Client-side caching in Chubby dramatically reduces consensus master contention.",
            "Both architectures rely on quorum majorities to maintain availability during partial network partitions.",
        ],
        "themes": [
            {
                "theme": "Consensus & Leader Election",
                "summary": "Both systems require strict quorum majorities to elect an authoritative leader.",
                "bullet_points": ["Raft uses randomized timers", "Chubby uses Paxos master leases"],
                "source_titles": ["Raft Consensus Protocol", "Chubby Lock Service"],
            },
            {
                "theme": "Fault Tolerance & Partition Safety",
                "summary": "State transitions remain safe as long as a majority of replicas stay connected.",
                "bullet_points": ["Split-brain prevention via terms and epochs"],
                "source_titles": ["Raft Consensus Protocol"],
            },
        ],
        "entities": ["Raft", "Paxos", "Chubby", "State Machine", "Heartbeat"],
        "source_attributions": [
            {
                "source_id": "src-1",
                "title": "Raft Consensus Protocol",
                "contribution": "Core consensus and log replication mechanics.",
            },
            {
                "source_id": "src-2",
                "title": "Chubby Lock Service",
                "contribution": "Practical distributed locking and client caching strategies.",
            },
        ],
    }

    mock_gw = make_mock_gateway("```json\n" + json.dumps(llm_payload) + "\n```")
    reducer = ExecutiveSummaryReducer(gateway=mock_gw)

    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, ExecutiveSummaryArtifact)
    assert artifact.title == "Synthesized Analysis of Distributed Consensus & Locking"
    assert len(artifact.key_takeaways) == 4
    assert len(artifact.themes) == 2
    assert "Raft" in artifact.entities
    assert len(artifact.source_attributions) == 2
    assert artifact.token_count > 0


@pytest.mark.asyncio
async def test_executive_summary_reducer_fallback_on_gateway_failure():
    sources = [
        {"id": "src-1", "title": "Raft Consensus Protocol", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=RuntimeError("Provider API timeout 504"))
    reducer = ExecutiveSummaryReducer(gateway=failing_gw)

    # Must NOT raise exception; must gracefully return valid ExecutiveSummaryArtifact
    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, ExecutiveSummaryArtifact)
    assert "Executive Summary:" in artifact.title
    assert len(artifact.key_takeaways) >= 2
    assert len(artifact.themes) >= 1
    assert len(artifact.source_attributions) == 2
    assert artifact.token_count > 0


@pytest.mark.asyncio
async def test_executive_summary_reducer_empty_sources():
    reducer = ExecutiveSummaryReducer()
    artifact = await reducer.reduce([])

    assert isinstance(artifact, ExecutiveSummaryArtifact)
    assert artifact.title == "Executive Summary"
    assert len(artifact.themes) == 0


# ── FAQ Reducer Tests ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_faq_reducer_success():
    sources = [
        {"id": "src-1", "title": "Raft Consensus Protocol", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    faq_payload = {
        "title": "Frequently Asked Questions: Consensus & Locking",
        "overview": "This guide covers common questions regarding Raft consensus protocols and Chubby distributed locking services.",
        "faqs": [
            {
                "question": "How does Raft guarantee that state machine transitions are consistent?",
                "answer": "Raft enforces that logs only commit once replicated to a strict majority of nodes, with the leader enforcing log matching invariants.",
                "category": "Architecture",
                "source_titles": ["Raft Consensus Protocol"],
            },
            {
                "question": "What role does Paxos play within Chubby?",
                "answer": "Chubby uses Paxos to coordinate agreement among its five replica nodes to elect an active master and commit lock state changes.",
                "category": "Core Mechanics",
                "source_titles": ["Chubby Lock Service"],
            },
            {
                "question": "How does Chubby protect the master replica from excessive read traffic?",
                "answer": "Chubby clients cache lock statuses and file contents aggressively. The master issues cache invalidations when modifications occur.",
                "category": "Performance",
                "source_titles": ["Chubby Lock Service"],
            },
        ],
    }

    mock_gw = make_mock_gateway(json.dumps(faq_payload))
    reducer = FAQReducer(gateway=mock_gw)

    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, FAQArtifact)
    assert artifact.title == "Frequently Asked Questions: Consensus & Locking"
    assert len(artifact.faqs) == 3
    assert artifact.total_questions == 3
    assert artifact.faqs[0].category == "Architecture"
    assert artifact.token_count > 0


@pytest.mark.asyncio
async def test_faq_reducer_fallback_on_gateway_failure():
    sources = [
        {"id": "src-1", "title": "Raft Consensus Protocol", "map_summary": SAMPLE_MAP_SUMMARY_1},
    ]

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=ValueError("Malformed JSON reply"))
    reducer = FAQReducer(gateway=failing_gw)

    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, FAQArtifact)
    assert "Frequently Asked Questions:" in artifact.title
    assert len(artifact.faqs) >= 1
    assert artifact.total_questions == len(artifact.faqs)
    assert artifact.faqs[0].question.startswith("What is the primary thesis")


# ── Study Guide Reducer Tests ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_study_guide_reducer_success():
    sources = [
        {"id": "src-1", "title": "Raft Consensus", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    mock_llm_json = {
        "title": "Study Guide: Distributed Consensus & Coordination",
        "overview": "Comprehensive study guide covering leader election, log replication, and distributed locks.",
        "glossary": [
            {
                "term": "Raft",
                "definition": "A consensus algorithm designed to be understandable and equivalent to Paxos.",
                "source_titles": ["Raft Consensus"],
            },
            {
                "term": "Chubby",
                "definition": "A coarse-grained distributed locking service developed by Google.",
                "source_titles": ["Chubby Lock Service"],
            },
        ],
        "core_concepts": [
            {
                "concept": "Leader Election",
                "explanation": "Nodes use randomized election timeouts to elect a unique cluster leader.",
                "key_takeaways": ["Prevents split votes", "Unidirectional log flow"],
                "source_titles": ["Raft Consensus"],
            }
        ],
        "quiz_questions": [
            {
                "question": "What is the primary role of a leader in Raft?",
                "options": [
                    "A) Managing client connections only",
                    "B) Directing log replication and safety invariants across followers",
                    "C) Computing hash algorithms",
                    "D) Distributing cryptographic tokens",
                ],
                "correct_answer": "B) Directing log replication and safety invariants across followers",
                "explanation": "Raft decomposes consensus by electing a leader who manages log replication.",
                "source_titles": ["Raft Consensus"],
            }
        ],
        "essay_prompts": [
            {
                "prompt": "Compare and contrast the fault-tolerance guarantees of Raft and Paxos.",
                "guidance": "Consider leader election overhead, split votes, and network partition recovery.",
                "source_titles": ["Raft Consensus"],
            }
        ],
        "source_attributions": [],
    }

    mock_gateway = make_mock_gateway(f"```json\n{json.dumps(mock_llm_json)}\n```")
    reducer = StudyGuideReducer(gateway=mock_gateway)
    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, StudyGuideArtifact)
    assert artifact.title == "Study Guide: Distributed Consensus & Coordination"
    assert len(artifact.glossary) == 2
    assert artifact.glossary[0].term == "Raft"
    assert artifact.glossary[0].source_titles == ["Raft Consensus"]
    assert len(artifact.core_concepts) == 1
    assert artifact.core_concepts[0].concept == "Leader Election"
    assert len(artifact.quiz_questions) == 1
    assert artifact.quiz_questions[0].correct_answer.startswith("B)")
    assert len(artifact.quiz_questions[0].options) == 4
    assert len(artifact.essay_prompts) == 1
    assert len(artifact.source_attributions) == 2


@pytest.mark.asyncio
async def test_study_guide_reducer_fallback_on_gateway_failure():
    sources = [
        {"id": "src-1", "title": "Raft Consensus", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=RuntimeError("LLM Gateway error"))
    reducer = StudyGuideReducer(gateway=failing_gw)

    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, StudyGuideArtifact)
    assert "Study Guide:" in artifact.title
    assert len(artifact.glossary) >= 2
    assert len(artifact.core_concepts) >= 2
    assert len(artifact.quiz_questions) >= 1
    assert len(artifact.essay_prompts) >= 1
    assert len(artifact.source_attributions) == 2


# ── Timeline Reducer Tests ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_timeline_reducer_success():
    sources = [
        {"id": "src-1", "title": "Raft Consensus", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    mock_llm_json = {
        "title": "Timeline: Evolution of Distributed Consensus & Coordination",
        "overview": "A chronological walk-through of modern consensus protocols from Paxos to Raft.",
        "eras": [
            {
                "name": "Classical Paxos & Distributed Locks Era",
                "time_range": "2006–2013",
                "summary": "Google pioneered Paxos deployment in Chubby for cluster management.",
            },
            {
                "name": "Understandable Consensus Era",
                "time_range": "2014–Present",
                "summary": "Ongaro and Ousterhout introduced Raft to simplify consensus learning and implementation.",
            },
        ],
        "events": [
            {
                "date": "2006",
                "title": "Chubby Lock Service Published",
                "description": "Google publishes the design and operational lessons of the Chubby distributed lock service using Paxos.",
                "significance": "Established practical Paxos implementation guidelines for industrial-scale infrastructure.",
                "era": "Classical Paxos & Distributed Locks Era",
                "source_titles": ["Chubby Lock Service"],
            },
            {
                "date": "2014",
                "title": "Raft Consensus Algorithm Introduced",
                "description": "Raft is introduced as an understandable alternative to Paxos with equivalent guarantees.",
                "significance": "Enabled widespread adoption of consensus in open-source systems like etcd and Consul.",
                "era": "Understandable Consensus Era",
                "source_titles": ["Raft Consensus"],
            },
        ],
        "total_events": 2,
        "source_attributions": [],
    }

    mock_gateway = make_mock_gateway(f"```json\n{json.dumps(mock_llm_json)}\n```")
    reducer = TimelineReducer(gateway=mock_gateway)
    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, TimelineArtifact)
    assert artifact.title == "Timeline: Evolution of Distributed Consensus & Coordination"
    assert len(artifact.eras) == 2
    assert len(artifact.events) == 2
    assert artifact.events[0].date == "2006"
    assert artifact.events[0].source_titles == ["Chubby Lock Service"]
    assert artifact.events[1].date == "2014"
    assert artifact.events[1].source_titles == ["Raft Consensus"]
    assert len(artifact.source_attributions) == 2


@pytest.mark.asyncio
async def test_timeline_reducer_fallback_on_gateway_failure():
    sources = [
        {"id": "src-1", "title": "Raft Consensus", "map_summary": SAMPLE_MAP_SUMMARY_1},
        {"id": "src-2", "title": "Chubby Lock Service", "map_summary": SAMPLE_MAP_SUMMARY_2},
    ]

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=RuntimeError("Gateway connection dropped"))
    reducer = TimelineReducer(gateway=failing_gw)

    artifact = await reducer.reduce(sources)

    assert isinstance(artifact, TimelineArtifact)
    assert "Chronological Timeline:" in artifact.title
    assert len(artifact.eras) >= 1
    assert len(artifact.events) >= 2
    assert artifact.events[0].significance is not None
    assert len(artifact.source_attributions) == 2


# ── Celery Worker Task Tests ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_async_generate_studio_artifact_task(db_session: AsyncSession):
    # Setup test User, Notebook, Source, and Artifact
    user = User(email="studio_tester@example.com", password_hash="argon2_hashed_secret")
    db_session.add(user)
    await db_session.flush()

    notebook = Notebook(user_id=user.id, title="Distributed Systems Research")
    db_session.add(notebook)
    await db_session.flush()

    source = Source(
        notebook_id=notebook.id,
        title="Raft Protocol",
        type="pdf",
        status="ready",
        map_summary=SAMPLE_MAP_SUMMARY_1,
    )
    db_session.add(source)
    await db_session.flush()

    artifact = Artifact(
        notebook_id=notebook.id,
        kind="summary",
        source_ids=[str(source.id)],
        status="queued",
    )
    db_session.add(artifact)
    await db_session.commit()

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=RuntimeError("Gateway offline"))

    # Execute async generator function directly with test DB
    content = await _async_generate_studio_artifact(
        artifact_id=str(artifact.id),
        notebook_id=str(notebook.id),
        kind="summary",
        source_ids=[str(source.id)],
        session=db_session,
        gateway=failing_gw,
    )

    assert content is not None
    assert "executive_overview" in content
    assert "key_takeaways" in content
    assert len(content["source_attributions"]) == 1

    # Verify DB status
    await db_session.refresh(artifact)
    assert artifact.status == "ready"
    assert artifact.error is None
    assert artifact.content is not None


@pytest.mark.asyncio
async def test_async_generate_studio_artifact_study_guide_and_timeline(db_session: AsyncSession):
    user = User(email="studio_tester_sg@example.com", password_hash="argon2_hashed_secret")
    db_session.add(user)
    await db_session.flush()

    notebook = Notebook(user_id=user.id, title="Study & Timeline Notebook")
    db_session.add(notebook)
    await db_session.flush()

    source = Source(
        notebook_id=notebook.id,
        title="Raft Protocol",
        type="pdf",
        status="ready",
        map_summary=SAMPLE_MAP_SUMMARY_1,
    )
    db_session.add(source)
    await db_session.flush()

    failing_gw = MagicMock()
    failing_gw.complete = AsyncMock(side_effect=RuntimeError("Gateway offline"))

    # 1. Study Guide
    sg_artifact = Artifact(
        notebook_id=notebook.id,
        kind="study_guide",
        source_ids=[str(source.id)],
        status="queued",
    )
    db_session.add(sg_artifact)
    await db_session.commit()

    sg_content = await _async_generate_studio_artifact(
        artifact_id=str(sg_artifact.id),
        notebook_id=str(notebook.id),
        kind="study_guide",
        source_ids=[str(source.id)],
        session=db_session,
        gateway=failing_gw,
    )
    assert sg_content is not None
    assert "glossary" in sg_content
    assert "quiz_questions" in sg_content

    # 2. Timeline
    tl_artifact = Artifact(
        notebook_id=notebook.id,
        kind="timeline",
        source_ids=[str(source.id)],
        status="queued",
    )
    db_session.add(tl_artifact)
    await db_session.commit()

    tl_content = await _async_generate_studio_artifact(
        artifact_id=str(tl_artifact.id),
        notebook_id=str(notebook.id),
        kind="timeline",
        source_ids=[str(source.id)],
        session=db_session,
        gateway=failing_gw,
    )
    assert tl_content is not None
    assert "events" in tl_content
    assert "eras" in tl_content


def test_resolve_max_tokens_preserves_nvidia_budget():
    from types import SimpleNamespace
    from app.studio.reducers import _resolve_max_tokens

    nvidia_gw = SimpleNamespace(
        provider_name="nvidia",
        config=SimpleNamespace(NVIDIA_MAX_TOKENS=16384),
    )
    openai_gw = SimpleNamespace(
        provider_name="openai",
        config=SimpleNamespace(NVIDIA_MAX_TOKENS=16384),
    )

    assert _resolve_max_tokens(nvidia_gw, 3500) == 16384
    assert _resolve_max_tokens(openai_gw, 3500) == 3500
