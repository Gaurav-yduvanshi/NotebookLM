"""
apps/api/app/services/chat_service.py
=====================================
Orchestrates streaming RAG conversations with:
- Strict tenant boundary enforcement
- Pre-allocated assistant message_id emitted in stream_start
- Real-time SSE token streaming
- Grounded refusal on low rerank confidence (< 0.25)
- User and Assistant message persistence in PostgreSQL
- Selected-source filtering pushdown
"""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.gateway import LLMGateway
from app.models.orm import Conversation, Message, Source
from app.rag.citation_verifier import CitationVerifier, SentenceBuffer
from app.rag.embeddings import QueryEmbeddingProvider, get_embedding_provider
from app.rag.parent_context import preload_parent_context
from app.rag.prompt_builder import PromptBuilder
from app.rag.query_rewriter import QueryRewriter
from app.rag.reranker import GROUNDED_REFUSAL_MESSAGE, CrossEncoderReranker
from app.rag.retrieval import HybridRetriever
from app.services.notebook_service import get_user_notebook

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ChatSessionContext:
    """Pre-validated session context ready for streaming execution."""

    notebook_id: uuid.UUID
    user_id: uuid.UUID
    question: str
    conversation_id: uuid.UUID
    source_ids: list[uuid.UUID] | None
    history: list[dict[str, str]]
    assistant_message_id: uuid.UUID
    selected_source_strs: list[str]


class ChatService:
    """Coordinates hybrid retrieval, reranking, generation, and message persistence."""

    def __init__(
        self,
        llm_gateway: LLMGateway | None = None,
        retriever: HybridRetriever | None = None,
        reranker: CrossEncoderReranker | None = None,
        query_rewriter: QueryRewriter | None = None,
        prompt_builder: PromptBuilder | None = None,
        embedding_provider: QueryEmbeddingProvider | None = None,
        citation_verifier: CitationVerifier | None = None,
    ) -> None:
        if llm_gateway is not None:
            self.llm_gateway = llm_gateway
        else:
            try:
                self.llm_gateway = LLMGateway()
            except ValueError:
                self.llm_gateway = LLMGateway(provider="ollama")

        self.retriever = retriever or HybridRetriever()
        self.reranker = reranker or CrossEncoderReranker()
        self.query_rewriter = query_rewriter or QueryRewriter(gateway=self.llm_gateway)
        self.prompt_builder = prompt_builder or PromptBuilder()
        self.embedding_provider = embedding_provider or get_embedding_provider()
        self.citation_verifier = citation_verifier or CitationVerifier(
            embedding_provider=self.embedding_provider
        )

    async def prepare_chat_session(
        self,
        db: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        conversation_id: uuid.UUID | None = None,
        source_ids: list[uuid.UUID] | None = None,
    ) -> ChatSessionContext:
        """Validate ownership and persist user message before starting HTTP streaming response."""
        # 1. Enforce tenant boundary: verify notebook ownership
        notebook = await get_user_notebook(db=db, notebook_id=notebook_id, user_id=user_id)
        if not notebook:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Notebook not found",
            )

        # 2. Validate selected source IDs belong to this notebook
        if source_ids is not None and len(source_ids) > 0:
            stmt = select(Source.id).where(
                Source.notebook_id == notebook_id,
                Source.id.in_(source_ids),
            )
            res = await db.execute(stmt)
            found_ids = set(res.scalars().all())
            if len(found_ids) != len(source_ids):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="One or more selected sources do not belong to this notebook",
                )

        # 3. Conversation management
        conversation: Conversation | None = None
        if conversation_id is not None:
            conv_stmt = select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.notebook_id == notebook_id,
            )
            conv_res = await db.execute(conv_stmt)
            conversation = conv_res.scalar_one_or_none()
            if not conversation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation not found",
                )
        else:
            conv_title = question[:60].strip() or "New Conversation"
            conversation = Conversation(
                notebook_id=notebook_id,
                title=conv_title,
            )
            db.add(conversation)
            await db.flush()

        # 4. Fetch prior message history (prior to this user turn)
        hist_stmt = (
            select(Message.role, Message.content)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.asc())
        )
        hist_res = await db.execute(hist_stmt)
        history = [{"role": str(r), "content": c} for r, c in hist_res.all()]

        # 5. Persist user message immediately
        selected_source_strs = [str(s) for s in source_ids] if source_ids is not None else []
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content=question,
            citations=[],
            selected_source_ids=selected_source_strs,
            usage={},
        )
        db.add(user_message)
        await db.commit()

        # 6. Pre-allocate assistant message_id for stream_start
        assistant_message_id = uuid.uuid4()

        return ChatSessionContext(
            notebook_id=notebook_id,
            user_id=user_id,
            question=question,
            conversation_id=conversation.id,
            source_ids=source_ids,
            history=history,
            assistant_message_id=assistant_message_id,
            selected_source_strs=selected_source_strs,
        )

    async def stream_chat_events(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
    ) -> AsyncIterator[str]:
        """Execute grounded RAG chat and yield Server-Sent Events."""
        # 7. Yield stream_start event immediately
        start_payload = {
            "message_id": str(ctx.assistant_message_id),
            "conversation_id": str(ctx.conversation_id),
        }
        yield f"event: stream_start\ndata: {json.dumps(start_payload)}\n\n"

        overall_start = time.perf_counter()

        # 8. Query rewriting
        t_rw_start = time.perf_counter()
        rewritten_query = await self.query_rewriter.rewrite(ctx.question, history=ctx.history)
        _ = (time.perf_counter() - t_rw_start) * 1000

        # 9. Hybrid Retrieval with selected-source pushdown
        t_ret_start = time.perf_counter()
        query_embedding = self.embedding_provider.get_query_embedding(rewritten_query)
        retrieved_chunks = await self.retriever.search(
            db,
            notebook_id=ctx.notebook_id,
            query_text=rewritten_query,
            query_embedding=query_embedding,
            embedding_model_id=self.embedding_provider.model_id,
            source_ids=ctx.source_ids,
        )
        retrieval_ms = round((time.perf_counter() - t_ret_start) * 1000)

        # 10. Cross-encoder Reranking
        t_rerank_start = time.perf_counter()
        rerank_result = await self.reranker.rerank(rewritten_query, retrieved_chunks)
        rerank_ms = round((time.perf_counter() - t_rerank_start) * 1000)

        # 11. Check grounded refusal threshold (< 0.25 score or zero candidates)
        if rerank_result.refusal_triggered or not rerank_result.chunks:
            ttft_ms = round((time.perf_counter() - overall_start) * 1000)
            refusal_text = rerank_result.refusal_message or GROUNDED_REFUSAL_MESSAGE

            yield f"event: token\ndata: {json.dumps({'text': refusal_text})}\n\n"

            total_ms = round((time.perf_counter() - overall_start) * 1000)
            usage_dict = {
                "prompt_tokens": 0,
                "completion_tokens": len(refusal_text.split()),
                "cost_usd": 0.0,
                "latency_ms": {
                    "retrieval": retrieval_ms,
                    "rerank": rerank_ms,
                    "ttft": ttft_ms,
                    "total": total_ms,
                },
            }

            assistant_msg = Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=refusal_text,
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
            db.add(assistant_msg)
            conv_stmt = select(Conversation).where(Conversation.id == ctx.conversation_id)
            c_res = await db.execute(conv_stmt)
            conv_obj = c_res.scalar_one_or_none()
            if conv_obj:
                conv_obj.updated_at = func.now()
            await db.commit()

            done_payload = {
                "message_id": str(ctx.assistant_message_id),
                "usage": usage_dict,
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
            return

        # 12. Preload distinct parent contexts & sibling children
        preloaded = await preload_parent_context(db, rerank_result.chunks)

        if not preloaded.parents:
            ttft_ms = round((time.perf_counter() - overall_start) * 1000)
            refusal_text = GROUNDED_REFUSAL_MESSAGE
            yield f"event: token\ndata: {json.dumps({'text': refusal_text})}\n\n"
            total_ms = round((time.perf_counter() - overall_start) * 1000)
            usage_dict = {
                "prompt_tokens": 0,
                "completion_tokens": len(refusal_text.split()),
                "cost_usd": 0.0,
                "latency_ms": {
                    "retrieval": retrieval_ms,
                    "rerank": rerank_ms,
                    "ttft": ttft_ms,
                    "total": total_ms,
                },
            }
            assistant_msg = Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=refusal_text,
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
            db.add(assistant_msg)
            conv_stmt = select(Conversation).where(Conversation.id == ctx.conversation_id)
            c_res = await db.execute(conv_stmt)
            conv_obj = c_res.scalar_one_or_none()
            if conv_obj:
                conv_obj.updated_at = func.now()
            await db.commit()
            done_payload = {
                "message_id": str(ctx.assistant_message_id),
                "usage": usage_dict,
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
            return

        # 13. Build injection-resistant XML prompt
        built_prompt = self.prompt_builder.build_prompt(
            ctx.question,
            parents=preloaded.parents,
            history=ctx.history[-6:],
        )

        # 14. Stream tokens from LLM Gateway & verify sentence-level citations
        first_token = True
        ttft_ms = 0
        sentence_buffer = SentenceBuffer()
        persisted_citations: list[dict[str, Any]] = []

        try:
            streamer = await self.llm_gateway.stream(built_prompt.messages)
            async for token in streamer:
                if first_token:
                    ttft_ms = round((time.perf_counter() - overall_start) * 1000)
                    first_token = False
                yield f"event: token\ndata: {json.dumps({'text': token})}\n\n"

                # Sub-align citations for completed sentences
                completed_sentences = sentence_buffer.append(token)
                for sentence in completed_sentences:
                    verify_results = self.citation_verifier.verify_sentence(sentence, preloaded)
                    for res in verify_results:
                        yield f"event: citation_verify\ndata: {json.dumps(res.to_sse_payload())}\n\n"
                        persisted_citations.append(res.to_db_dict())

            # Flush any remaining sentence text at stream termination
            trailing_sentences = sentence_buffer.flush()
            for sentence in trailing_sentences:
                verify_results = self.citation_verifier.verify_sentence(sentence, preloaded)
                for res in verify_results:
                    yield f"event: citation_verify\ndata: {json.dumps(res.to_sse_payload())}\n\n"
                    persisted_citations.append(res.to_db_dict())
        except Exception as exc:
            log.error("llm_stream_error", error=str(exc))
            err_text = (
                f"\n\n[LLM Service Notice: Unable to generate response ({exc}). "
                "Please verify your LLM provider credentials and network connectivity.]"
            )
            yield f"event: token\ndata: {json.dumps({'text': err_text})}\n\n"

            total_ms = round((time.perf_counter() - overall_start) * 1000)
            usage_dict = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_usd": 0.0,
                "latency_ms": {
                    "retrieval": retrieval_ms,
                    "rerank": rerank_ms,
                    "ttft": ttft_ms,
                    "total": total_ms,
                },
            }
            assistant_msg = Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=err_text.strip(),
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
            db.add(assistant_msg)
            try:
                await db.commit()
            except Exception:
                await db.rollback()

            done_payload = {
                "message_id": str(ctx.assistant_message_id),
                "usage": usage_dict,
                "error": str(exc),
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
            return

        if first_token:
            ttft_ms = round((time.perf_counter() - overall_start) * 1000)

        total_ms = round((time.perf_counter() - overall_start) * 1000)
        llm_usage = streamer.usage
        usage_dict = {
            "prompt_tokens": llm_usage.input_tokens,
            "completion_tokens": llm_usage.output_tokens,
            "cost_usd": round(llm_usage.cost_usd, 6),
            "latency_ms": {
                "retrieval": retrieval_ms,
                "rerank": rerank_ms,
                "ttft": ttft_ms,
                "total": total_ms,
            },
        }

        # 15. Persist assistant message in PostgreSQL
        assistant_msg = Message(
            id=ctx.assistant_message_id,
            conversation_id=ctx.conversation_id,
            role="assistant",
            content=streamer.accumulated_text,
            citations=persisted_citations,
            selected_source_ids=ctx.selected_source_strs,
            usage=usage_dict,
        )
        db.add(assistant_msg)
        conv_stmt = select(Conversation).where(Conversation.id == ctx.conversation_id)
        c_res = await db.execute(conv_stmt)
        conv_obj = c_res.scalar_one_or_none()
        if conv_obj:
            conv_obj.updated_at = func.now()
        await db.commit()

        # 16. Emit final done event with usage accounting
        done_payload = {
            "message_id": str(ctx.assistant_message_id),
            "usage": usage_dict,
        }
        yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"

    async def execute_chat_stream(
        self,
        db: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        conversation_id: uuid.UUID | None = None,
        source_ids: list[uuid.UUID] | None = None,
    ) -> AsyncIterator[str]:
        """Convenience method combining prepare and stream."""
        ctx = await self.prepare_chat_session(
            db,
            notebook_id=notebook_id,
            user_id=user_id,
            question=question,
            conversation_id=conversation_id,
            source_ids=source_ids,
        )
        async for event in self.stream_chat_events(db, ctx):
            yield event


async def list_conversation_messages(
    db: AsyncSession,
    *,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None = None,
) -> list[Message]:
    """Retrieve chat history enforcing notebook ownership."""
    notebook = await get_user_notebook(db=db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    stmt = (
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.notebook_id == notebook_id)
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)

    stmt = stmt.order_by(Message.created_at.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())
