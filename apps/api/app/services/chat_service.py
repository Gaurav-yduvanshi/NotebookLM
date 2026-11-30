"""
apps/api/app/services/chat_service.py
=====================================
Orchestrates streaming RAG conversations with:
- Strict tenant boundary enforcement
- Pre-allocated assistant message_id emitted in stream_start
- Real-time SSE token streaming
- Grounded refusal only when retrieval/evidence checks find no support
- User and Assistant message persistence in PostgreSQL
- Selected-source filtering pushdown
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.image_utils import (
    ALLOWED_CHAT_IMAGE_MIMES,
    ALLOWED_CHAT_PIL_FORMATS,
    encode_image_bytes_for_vlm,
)
from app.core.logging import get_request_id
from app.core.metrics import (
    observe_rag_stage,
    record_rag_citations,
    record_rag_query,
)
from app.core.tracing import start_span
from app.llm.gateway import LLMGateway
from app.models.orm import Conversation, Message, Source
from app.models.schemas import (
    AudioGenerationOptions,
    ChatAttachmentIn,
    ChatAttachmentUploadUrlResponse,
)
from app.rag.audio_command import AudioCommandParser, ParsedAudioCommand
from app.rag.citation_verifier import CitationVerifier, SentenceBuffer
from app.rag.embeddings import QueryEmbeddingProvider, get_embedding_provider
from app.rag.evidence import EvidenceEvaluator
from app.rag.parent_context import PreloadedContext, preload_parent_context
from app.rag.prompt_builder import PromptBuilder
from app.rag.query_cache import CachedQueryResult, RedisQueryCache, now_iso_utc
from app.rag.query_intent import QueryIntent, classify_query_intent
from app.rag.query_rewriter import QueryRewriter
from app.rag.reranker import GROUNDED_REFUSAL_MESSAGE, CrossEncoderReranker
from app.rag.retrieval import HybridRetriever
from app.services.artifact_service import create_notebook_artifact
from app.services.notebook_service import get_user_notebook
from app.services.source_service import sanitize_filename
from app.services.storage_service import storage_service
from app.studio.tts import validate_tts_provider_config

log = structlog.get_logger(__name__)


def hydrate_attachment_urls(
    attachments: Sequence[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Return attachment dicts enriched with short-lived presigned view URLs."""
    if not attachments:
        return []
    hydrated: list[dict[str, Any]] = []
    for raw in attachments:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        key = item.get("storage_key")
        if isinstance(key, str) and key:
            try:
                item["view_url"] = storage_service.generate_presigned_view_url(key)
            except Exception:
                item["view_url"] = None
        hydrated.append(item)
    return hydrated


async def create_chat_attachment_upload_url(
    db: AsyncSession,
    *,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    size: int,
    mime_type: str,
) -> ChatAttachmentUploadUrlResponse:
    """Validate ownership and mint a presigned S3 upload URL for a pasted chat image."""
    notebook = await get_user_notebook(db=db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )
    normalized_mime = mime_type.strip().lower()
    if normalized_mime not in ALLOWED_CHAT_IMAGE_MIMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image MIME type. Use PNG, JPEG, WebP, or GIF.",
        )
    if size <= 0 or size > settings.CHAT_IMAGE_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"Attached image exceeds maximum size of "
                f"{settings.CHAT_IMAGE_MAX_BYTES // (1024 * 1024)} MB"
            ),
        )

    clean_name = sanitize_filename(filename)
    attachment_id = uuid.uuid4()
    storage_key = f"chat-attachments/{notebook_id}/{attachment_id}/{clean_name}"
    put_url = storage_service.generate_presigned_upload_url(
        key=storage_key,
        mime_type=normalized_mime,
    )
    view_url = storage_service.generate_presigned_view_url(key=storage_key)

    log.info(
        "chat_attachment_upload_url_generated",
        attachment_id=str(attachment_id),
        notebook_id=str(notebook_id),
        user_id=str(user_id),
        storage_key=storage_key,
    )
    return ChatAttachmentUploadUrlResponse(
        attachment_id=attachment_id,
        storage_key=storage_key,
        put_url=put_url,
        view_url=view_url,
        headers={"Content-Type": normalized_mime},
    )


@dataclass(frozen=True, slots=True)
class ChatSessionContext:
    """Pre-validated session context ready for streaming execution."""

    notebook_id: uuid.UUID
    user_id: uuid.UUID
    question: str
    conversation_id: uuid.UUID
    source_ids: list[uuid.UUID] | None
    history: list[dict[str, Any]]
    assistant_message_id: uuid.UUID
    selected_source_strs: list[str]
    notebook_version: int = 1
    tts_provider: str | None = None
    attachments: tuple[dict[str, Any], ...] = ()

    @property
    def has_attachments(self) -> bool:
        return bool(self.attachments)


class ChatService:
    """Coordinates hybrid retrieval, reranking, caching, audio commands, and persistence."""

    def __init__(
        self,
        llm_gateway: LLMGateway | None = None,
        retriever: HybridRetriever | None = None,
        reranker: CrossEncoderReranker | None = None,
        query_rewriter: QueryRewriter | None = None,
        prompt_builder: PromptBuilder | None = None,
        embedding_provider: QueryEmbeddingProvider | None = None,
        citation_verifier: CitationVerifier | None = None,
        evidence_evaluator: EvidenceEvaluator | None = None,
        query_cache: RedisQueryCache | None = None,
        audio_command_parser: AudioCommandParser | None = None,
    ) -> None:
        if llm_gateway is not None:
            self.llm_gateway = llm_gateway
        else:
            gateway_config = settings
            if (
                settings.LLM_PROVIDER == "nvidia"
                and settings.NVIDIA_CHAT_ENABLE_THINKING is not None
            ):
                gateway_config = settings.model_copy(
                    update={"NVIDIA_ENABLE_THINKING": settings.NVIDIA_CHAT_ENABLE_THINKING}
                )
            try:
                self.llm_gateway = LLMGateway(config=gateway_config)
            except ValueError:
                self.llm_gateway = LLMGateway(provider="ollama", config=gateway_config)

        self.retriever = retriever or HybridRetriever()
        self.reranker = reranker or CrossEncoderReranker()
        self.query_rewriter = query_rewriter or QueryRewriter(gateway=self.llm_gateway)
        self.prompt_builder = prompt_builder or PromptBuilder()
        self.embedding_provider = embedding_provider or get_embedding_provider()
        self.citation_verifier = citation_verifier or CitationVerifier(
            embedding_provider=self.embedding_provider
        )
        self.evidence_evaluator = evidence_evaluator or EvidenceEvaluator()
        self.query_cache = query_cache or RedisQueryCache()
        self.audio_command_parser = audio_command_parser or AudioCommandParser()

    async def prepare_chat_session(
        self,
        db: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        conversation_id: uuid.UUID | None = None,
        source_ids: list[uuid.UUID] | None = None,
        tts_provider: str | None = None,
        attachments: Sequence[ChatAttachmentIn] | None = None,
    ) -> ChatSessionContext:
        """Validate ownership, attachments, and persist user message before HTTP streaming."""
        # 1. Enforce tenant boundary: verify notebook ownership
        notebook = await get_user_notebook(db=db, notebook_id=notebook_id, user_id=user_id)
        if not notebook:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Notebook not found",
            )

        clean_question = (question or "").strip()
        attachment_items = list(attachments or [])
        if not clean_question and not attachment_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a question or attach at least one image.",
            )
        if len(attachment_items) > settings.CHAT_MAX_IMAGES_PER_MESSAGE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"At most {settings.CHAT_MAX_IMAGES_PER_MESSAGE} images per message.",
            )

        expected_prefix = f"chat-attachments/{notebook_id}/"
        serialized_attachments: list[dict[str, Any]] = []
        for att in attachment_items:
            if not att.storage_key.startswith(expected_prefix) or ".." in att.storage_key:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid chat attachment storage key for this notebook",
                )
            serialized_attachments.append(
                {
                    "id": str(att.id),
                    "storage_key": att.storage_key,
                    "mime_type": att.mime_type,
                    "filename": sanitize_filename(att.filename),
                    "size": att.size,
                    "width": att.width,
                    "height": att.height,
                }
            )

        # 2. Validate selected source IDs belong to this notebook
        unique_source_ids = list(dict.fromkeys(source_ids)) if source_ids is not None else None
        if unique_source_ids:
            stmt = select(Source.id).where(
                Source.notebook_id == notebook_id,
                Source.id.in_(unique_source_ids),
            )
            res = await db.execute(stmt)
            found_ids = set(res.scalars().all())
            if len(found_ids) != len(unique_source_ids):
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
            conv_title = (
                clean_question[:60]
                or (serialized_attachments[0]["filename"][:60] if serialized_attachments else "")
                or "New Conversation"
            )
            conversation = Conversation(
                notebook_id=notebook_id,
                title=conv_title,
            )
            db.add(conversation)
            await db.flush()

        # 4. Fetch prior message history (prior to this user turn)
        hist_stmt = (
            select(Message.role, Message.content, Message.attachments)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.asc())
        )
        hist_res = await db.execute(hist_stmt)
        history = [
            {
                "role": str(r),
                "content": c,
                "attachments": list(atts or []),
            }
            for r, c, atts in hist_res.all()
        ]

        # 5. Persist user message immediately
        selected_source_strs = [str(s) for s in source_ids] if source_ids is not None else []
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content=clean_question,
            citations=[],
            selected_source_ids=selected_source_strs,
            attachments=serialized_attachments,
            usage={},
        )
        db.add(user_message)
        await db.commit()

        # 6. Pre-allocate assistant message_id for stream_start
        assistant_message_id = uuid.uuid4()

        return ChatSessionContext(
            notebook_id=notebook_id,
            user_id=user_id,
            question=clean_question,
            conversation_id=conversation.id,
            source_ids=source_ids,
            history=history,
            assistant_message_id=assistant_message_id,
            selected_source_strs=selected_source_strs,
            notebook_version=notebook.notebook_version,
            tts_provider=tts_provider,
            attachments=tuple(serialized_attachments),
        )

    async def _load_attachment_data_uris(
        self,
        attachments: tuple[dict[str, Any], ...],
    ) -> list[str]:
        """Download, validate, and normalize attached images from storage into data URIs."""
        data_uris: list[str] = []
        for att in attachments:
            key = str(att["storage_key"])

            def _fetch_sync(storage_key: str = key) -> bytes:
                obj = storage_service.client.get_object(
                    Bucket=settings.S3_BUCKET_UPLOADS,
                    Key=storage_key,
                )
                return bytes(obj["Body"].read())

            raw_bytes = await asyncio.to_thread(_fetch_sync)
            data_uri, _, _ = encode_image_bytes_for_vlm(
                raw_bytes,
                allowed_formats=ALLOWED_CHAT_PIL_FORMATS,
                max_dim=settings.CHAT_IMAGE_MAX_DIMENSION,
            )
            data_uris.append(data_uri)
        return data_uris

    async def _emit_stream_notice(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
        notice_text: str,
        overall_start: float,
    ) -> AsyncIterator[str]:
        """Stream a non-fatal notice, persist assistant turn, and emit done."""
        yield f"event: token\ndata: {json.dumps({'text': notice_text})}\n\n"
        total_ms = round((time.perf_counter() - overall_start) * 1000)
        usage_dict = {
            "prompt_tokens": 0,
            "completion_tokens": len(notice_text.split()),
            "cost_usd": 0.0,
            "latency_ms": {"total": total_ms},
        }
        db.add(
            Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=notice_text,
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
        )
        await db.commit()
        done_data = json.dumps(
            {"message_id": str(ctx.assistant_message_id), "usage": usage_dict}
        )
        yield f"event: done\ndata: {done_data}\n\n"

    async def _handle_audio_command(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
        cmd: ParsedAudioCommand,
        overall_start: float,
    ) -> AsyncIterator[str]:
        """Handle explicit chat-to-audio generation command and yield SSE events."""
        chosen_provider = (
            cmd.tts_provider or ctx.tts_provider or settings.TTS_PROVIDER
        ).lower()
        avail, reason = validate_tts_provider_config(chosen_provider, settings)
        if not avail:
            notice = (
                f"Unable to generate Audio Overview using **{chosen_provider}**: "
                f"{reason}. Please configure the required environment variable or choose "
                "`kokoro` / `edge`."
            )
            yield f"event: token\ndata: {json.dumps({'text': notice})}\n\n"
            total_ms = round((time.perf_counter() - overall_start) * 1000)
            usage_dict = {
                "prompt_tokens": 0,
                "completion_tokens": len(notice.split()),
                "cost_usd": 0.0,
                "latency_ms": {"total": total_ms},
            }
            assistant_msg = Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=notice,
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
            db.add(assistant_msg)
            await db.commit()
            done_data = json.dumps(
                {"message_id": str(ctx.assistant_message_id), "usage": usage_dict}
            )
            yield f"event: done\ndata: {done_data}\n\n"
            return

        options = AudioGenerationOptions(
            tts_provider=chosen_provider,  # type: ignore[arg-type]
            target_duration_minutes=cmd.target_duration_minutes,
            custom_instructions=cmd.custom_instructions or None,
            style=cmd.style,
            rules=cmd.rules,
        )
        try:
            created = await create_notebook_artifact(
                db=db,
                notebook_id=ctx.notebook_id,
                user_id=ctx.user_id,
                kind="audio",
                source_ids=ctx.source_ids,
                options=options,
            )
        except HTTPException as exc:
            err_msg = f"Could not start Audio Overview generation: {exc.detail}"
            yield f"event: token\ndata: {json.dumps({'text': err_msg})}\n\n"
            total_ms = round((time.perf_counter() - overall_start) * 1000)
            usage_dict = {
                "prompt_tokens": 0,
                "completion_tokens": len(err_msg.split()),
                "cost_usd": 0.0,
                "latency_ms": {"total": total_ms},
            }
            db.add(
                Message(
                    id=ctx.assistant_message_id,
                    conversation_id=ctx.conversation_id,
                    role="assistant",
                    content=err_msg,
                    citations=[],
                    selected_source_ids=ctx.selected_source_strs,
                    usage=usage_dict,
                )
            )
            await db.commit()
            done_data = json.dumps(
                {"message_id": str(ctx.assistant_message_id), "usage": usage_dict}
            )
            yield f"event: done\ndata: {done_data}\n\n"
            return

        artifact_payload = {
            "artifact_id": str(created.artifact_id),
            "kind": "audio",
            "status": created.status,
            "options": options.model_dump(exclude_none=True),
        }
        yield f"event: artifact_created\ndata: {json.dumps(artifact_payload)}\n\n"

        dur_label = (
            f"~{cmd.target_duration_minutes:.1f} min"
            if cmd.target_duration_minutes
            else "3–5 min (450–650 words @ ~140 WPM)"
        )
        rules_lines = (
            "\n".join(f"- {r}" for r in cmd.rules)
            if cmd.rules
            else "- General two-host synthesis"
        )
        confirmation = (
            f"Queued **Audio Overview** generation in Studio.\n\n"
            f"- **TTS Engine:** `{chosen_provider}`\n"
            f"- **Target Length:** {dur_label}\n"
            f"- **Applied Rules:**\n{rules_lines}\n\n"
            "You can monitor progress and play the synchronized transcript in the **Studio** panel."
        )
        yield f"event: token\ndata: {json.dumps({'text': confirmation})}\n\n"

        total_ms = round((time.perf_counter() - overall_start) * 1000)
        usage_dict = {
            "prompt_tokens": 0,
            "completion_tokens": len(confirmation.split()),
            "cost_usd": 0.0,
            "artifact_id": str(created.artifact_id),
            "kind": "audio",
            "tts_provider": chosen_provider,
            "latency_ms": {"total": total_ms},
        }
        db.add(
            Message(
                id=ctx.assistant_message_id,
                conversation_id=ctx.conversation_id,
                role="assistant",
                content=confirmation,
                citations=[],
                selected_source_ids=ctx.selected_source_strs,
                usage=usage_dict,
            )
        )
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

    async def stream_chat_events(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
    ) -> AsyncIterator[str]:
        """Execute grounded RAG chat and yield Server-Sent Events."""
        query_id = str(uuid.uuid4())
        request_id = get_request_id()
        intent = classify_query_intent(ctx.question)
        with start_span(
            "rag.chat.stream",
            tracer_name="notebook_clone.rag",
            attributes={
                "notebook.id": str(ctx.notebook_id),
                "rag.query_id": query_id,
                "rag.intent": intent.value,
                "rag.selected_sources": (
                    len(ctx.source_ids) if ctx.source_ids is not None else -1
                ),
            },
        ) as root_span:
            async for sse_chunk in self._stream_chat_events_traced(
                db,
                ctx,
                query_id=query_id,
                request_id=request_id,
                intent=intent,
                root_span=root_span,
            ):
                yield sse_chunk

    async def _stream_chat_events_traced(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
        *,
        query_id: str,
        request_id: str,
        intent: QueryIntent,
        root_span: Any,
    ) -> AsyncIterator[str]:
        """Internal traced implementation of RAG SSE streaming."""
        log.info(
            "rag_query_started",
            query_id=query_id,
            request_id=request_id,
            notebook_id=str(ctx.notebook_id),
            query_intent=intent.value,
            selected_source_count=len(ctx.source_ids) if ctx.source_ids is not None else None,
        )

        # 7. Yield stream_start event immediately
        start_payload: dict[str, Any] = {
            "message_id": str(ctx.assistant_message_id),
            "conversation_id": str(ctx.conversation_id),
        }
        if ctx.has_attachments:
            start_payload["attachments"] = hydrate_attachment_urls(ctx.attachments)
        yield f"event: stream_start\ndata: {json.dumps(start_payload)}\n\n"

        overall_start = time.perf_counter()

        # 7a. Load and validate any attached user images before LLM generation
        image_data_uris: list[str] = []
        if ctx.has_attachments:
            if not self.llm_gateway.supports_vision:
                async for event in self._emit_stream_notice(
                    db,
                    ctx,
                    (
                        f"Configured LLM provider `{self.llm_gateway.provider_name}` does not "
                        "support image attachments. Switch to `nvidia`, `openai`, or an Ollama "
                        "vision model."
                    ),
                    overall_start,
                ):
                    yield event
                record_rag_query(intent.value, "error")
                return
            try:
                image_data_uris = await self._load_attachment_data_uris(ctx.attachments)
            except Exception as exc:
                log.warning(
                    "chat_attachment_load_failed",
                    query_id=query_id,
                    error=str(exc),
                )
                async for event in self._emit_stream_notice(
                    db,
                    ctx,
                    f"Unable to read attached image(s): {exc}",
                    overall_start,
                ):
                    yield event
                record_rag_query(intent.value, "error")
                return

        # 7b. Image-only queries (no typed text) answer directly via multimodal VLM
        if ctx.has_attachments and not ctx.question:
            async for event in self._stream_llm_and_persist(
                db,
                ctx,
                query_id=query_id,
                intent=intent,
                root_span=root_span,
                overall_start=overall_start,
                preloaded=PreloadedContext(
                    parents=[],
                    parent_to_children={},
                    child_to_parent_index={},
                    parent_id_to_citation_index={},
                ),
                image_data_uris=image_data_uris,
                retrieval_ms=0,
                rerank_ms=0,
                query_hash=None,
            ):
                yield event
            return

        # 7c. Check for explicit Chat-to-Audio generation command
        audio_cmd = await self.audio_command_parser.detect_and_parse(
            ctx.question,
            default_provider=ctx.tts_provider,
            gateway=self.llm_gateway,
        )
        if audio_cmd.is_audio_command:
            async for event in self._handle_audio_command(db, ctx, audio_cmd, overall_start):
                yield event
            observe_rag_stage("total", time.perf_counter() - overall_start)
            record_rag_query(intent.value, "audio_command")
            return

        # 8. Query rewriting
        t_rw_start = time.perf_counter()
        with start_span("rag.query_rewrite", tracer_name="notebook_clone.rag"):
            rewritten_query = (
                ctx.question
                if intent == QueryIntent.OVERVIEW
                else await self.query_rewriter.rewrite(ctx.question, history=ctx.history)
            )
        rewrite_sec = time.perf_counter() - t_rw_start
        observe_rag_stage("rewrite", rewrite_sec)
        rewrite_ms = round(rewrite_sec * 1000)
        log.info(
            "rag_query_rewritten",
            query_id=query_id,
            query_intent=intent.value,
            rewrite_ms=rewrite_ms,
        )

        # 8b. Redis Query Cache lookup keyed by (notebook_id, notebook_version, query_hash)
        # Skip cache when user attached images so different screenshots never collide.
        query_hash: str | None = None
        cached_hit: CachedQueryResult | None = None
        t_cache_start = time.perf_counter()
        if not ctx.has_attachments:
            query_hash = RedisQueryCache.build_query_hash(
                rewritten_query=rewritten_query,
                source_ids=ctx.source_ids,
                intent=intent.value,
                embedding_model_id=self.embedding_provider.model_id,
                llm_provider=self.llm_gateway.provider_name,
                llm_model=self.llm_gateway.model,
            )
            with start_span("rag.query_cache.get", tracer_name="notebook_clone.rag") as cache_span:
                cached_hit = await self.query_cache.get(
                    ctx.notebook_id,
                    ctx.notebook_version,
                    query_hash,
                )
                if cache_span is not None:
                    cache_span.set_attribute("rag.cache_hit", cached_hit is not None)
            observe_rag_stage("cache_lookup", time.perf_counter() - t_cache_start)
        if cached_hit is not None:
            cache_ms = round((time.perf_counter() - t_cache_start) * 1000)
            ttft_sec = time.perf_counter() - overall_start
            ttft_ms = round(ttft_sec * 1000)
            observe_rag_stage("ttft", ttft_sec)
            if root_span is not None:
                root_span.set_attribute("rag.cache_hit", True)
                root_span.set_attribute("rag.outcome", "cache_hit")
                root_span.set_attribute("rag.ttft_ms", ttft_ms)
            # Stream cached text and verified citation payloads
            if cached_hit.answer_text:
                yield f"event: token\ndata: {json.dumps({'text': cached_hit.answer_text})}\n\n"
            for sse_cite in cached_hit.sse_citations:
                yield f"event: citation_verify\ndata: {json.dumps(sse_cite)}\n\n"

            total_sec = time.perf_counter() - overall_start
            total_ms = round(total_sec * 1000)
            observe_rag_stage("total", total_sec)
            record_rag_query(intent.value, "cache_hit")
            usage_dict = {
                "prompt_tokens": cached_hit.prompt_tokens,
                "completion_tokens": cached_hit.completion_tokens,
                "cost_usd": 0.0,
                "cache_hit": True,
                "latency_ms": {
                    "cache": cache_ms,
                    "ttft": ttft_ms,
                    "total": total_ms,
                },
            }
            db.add(
                Message(
                    id=ctx.assistant_message_id,
                    conversation_id=ctx.conversation_id,
                    role="assistant",
                    content=cached_hit.answer_text,
                    citations=cached_hit.db_citations,
                    selected_source_ids=ctx.selected_source_strs,
                    usage=usage_dict,
                )
            )
            conv_stmt = select(Conversation).where(Conversation.id == ctx.conversation_id)
            c_res = await db.execute(conv_stmt)
            conv_obj = c_res.scalar_one_or_none()
            if conv_obj:
                conv_obj.updated_at = func.now()
            await db.commit()
            log.info(
                "rag_query_cache_hit",
                query_id=query_id,
                notebook_id=str(ctx.notebook_id),
                notebook_version=ctx.notebook_version,
                cache_ms=cache_ms,
                total_ms=total_ms,
            )
            done_data = json.dumps(
                {"message_id": str(ctx.assistant_message_id), "usage": usage_dict}
            )
            yield f"event: done\ndata: {done_data}\n\n"
            return

        # 9. Hybrid or representative retrieval with selected-source pushdown
        t_ret_start = time.perf_counter()
        retrieval_method = "representative" if intent == QueryIntent.OVERVIEW else "hybrid"
        with start_span(
            "rag.retrieval.hybrid",
            tracer_name="notebook_clone.rag",
            attributes={"rag.retrieval_method": retrieval_method},
        ) as ret_span:
            try:
                if intent == QueryIntent.OVERVIEW:
                    retrieved_chunks, retrieval_diagnostics = (
                        await self.retriever.search_representative_with_diagnostics(
                            db,
                            notebook_id=ctx.notebook_id,
                            source_ids=ctx.source_ids,
                        )
                    )
                else:
                    t_emb_start = time.perf_counter()
                    with start_span(
                        "rag.embed_query",
                        tracer_name="notebook_clone.rag",
                        attributes={"embedding.model_id": self.embedding_provider.model_id},
                    ):
                        aget_emb = getattr(
                            self.embedding_provider, "aget_query_embedding_optional", None
                        )
                        if callable(aget_emb):
                            query_embedding = await aget_emb(rewritten_query)
                        else:
                            query_embedding = await asyncio.to_thread(
                                self.embedding_provider.get_query_embedding_optional,
                                rewritten_query,
                            )
                    observe_rag_stage("embed_query", time.perf_counter() - t_emb_start)
                    if query_embedding is None:
                        retrieval_method = "bm25_fallback"
                        log.warning(
                            "query_embedding_unavailable_using_bm25",
                            query_id=query_id,
                            model=self.embedding_provider.model_id,
                        )
                    retrieved_chunks, retrieval_diagnostics = (
                        await self.retriever.search_with_diagnostics(
                            db,
                            notebook_id=ctx.notebook_id,
                            query_text=rewritten_query,
                            query_embedding=query_embedding,
                            embedding_model_id=self.embedding_provider.model_id,
                            source_ids=ctx.source_ids,
                            limit=settings.RERANKER_CANDIDATE_LIMIT,
                        )
                    )
            except Exception as exc:
                observe_rag_stage("retrieve", time.perf_counter() - t_ret_start)
                record_rag_query(intent.value, "error")
                log.exception(
                    "rag_retrieval_failed",
                    query_id=query_id,
                    retrieval_method=retrieval_method,
                    error_type=type(exc).__name__,
                )
                raise
            if ret_span is not None:
                ret_span.set_attribute("rag.retrieval_method", retrieval_method)
                ret_span.set_attribute("rag.vector_results", retrieval_diagnostics.vector_results)
                ret_span.set_attribute("rag.bm25_results", retrieval_diagnostics.bm25_results)
                ret_span.set_attribute("rag.unique_chunks", retrieval_diagnostics.unique_chunks)
                ret_span.set_attribute("rag.returned_chunks", len(retrieved_chunks))
        retrieve_sec = time.perf_counter() - t_ret_start
        observe_rag_stage("retrieve", retrieve_sec)
        retrieval_ms = round(retrieve_sec * 1000)
        log.info(
            "rag_retrieval_completed",
            query_id=query_id,
            retrieval_method=retrieval_method,
            vector_results=retrieval_diagnostics.vector_results,
            bm25_results=retrieval_diagnostics.bm25_results,
            merged_results=retrieval_diagnostics.merged_results,
            unique_chunks=retrieval_diagnostics.unique_chunks,
            returned_chunks=len(retrieved_chunks),
            retrieval_ms=retrieval_ms,
        )

        # 10. Cross-encoder Reranking
        t_rerank_start = time.perf_counter()
        with start_span(
            "rag.rerank",
            tracer_name="notebook_clone.rag",
            attributes={"rag.candidate_count": len(retrieved_chunks)},
        ) as rerank_span:
            rerank_result = await self.reranker.rerank(rewritten_query, retrieved_chunks)
            rerank_sec = time.perf_counter() - t_rerank_start
            observe_rag_stage("rerank", rerank_sec)
            rerank_ms = round(rerank_sec * 1000)
            evidence_decision = self.evidence_evaluator.evaluate(
                ctx.question,
                rerank_result,
                intent=intent,
            )
            if rerank_span is not None:
                rerank_span.set_attribute("rag.reranker_type", rerank_result.reranker_type)
                rerank_span.set_attribute("rag.sufficient", evidence_decision.sufficient)
                if rerank_result.top_score is not None:
                    rerank_span.set_attribute("rag.top_score", round(rerank_result.top_score, 4))
        log.info(
            "rag_evidence_evaluated",
            query_id=query_id,
            reranker_type=rerank_result.reranker_type,
            reranker_scores=[round(item.rerank_score, 4) for item in rerank_result.chunks],
            top_score=(
                round(rerank_result.top_score, 4)
                if rerank_result.top_score is not None
                else None
            ),
            threshold=rerank_result.min_score,
            sufficient=evidence_decision.sufficient,
            reason=evidence_decision.reason,
            matched_terms=evidence_decision.matched_terms,
            query_terms=evidence_decision.query_terms,
            reranked_chunks=len(rerank_result.chunks),
            rerank_ms=rerank_ms,
        )

        # 11. Refuse only when retrieved text does not support this query intent
        # and no direct user images were attached to analyze visually.
        if not evidence_decision.sufficient:
            if ctx.has_attachments:
                async for event in self._stream_llm_and_persist(
                    db,
                    ctx,
                    query_id=query_id,
                    intent=intent,
                    root_span=root_span,
                    overall_start=overall_start,
                    preloaded=PreloadedContext(
                        parents=[],
                        parent_to_children={},
                        child_to_parent_index={},
                        parent_id_to_citation_index={},
                    ),
                    image_data_uris=image_data_uris,
                    retrieval_ms=retrieval_ms,
                    rerank_ms=rerank_ms,
                    query_hash=None,
                ):
                    yield event
                return

            ttft_sec = time.perf_counter() - overall_start
            ttft_ms = round(ttft_sec * 1000)
            observe_rag_stage("ttft", ttft_sec)
            refusal_text = rerank_result.refusal_message or GROUNDED_REFUSAL_MESSAGE

            yield f"event: token\ndata: {json.dumps({'text': refusal_text})}\n\n"

            total_sec = time.perf_counter() - overall_start
            total_ms = round(total_sec * 1000)
            observe_rag_stage("total", total_sec)
            record_rag_query(intent.value, "refused")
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
            log.info(
                "rag_query_completed",
                query_id=query_id,
                status="refused",
                llm_invoked=False,
                evidence_reason=evidence_decision.reason,
                total_ms=total_ms,
            )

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
        t_preload_start = time.perf_counter()
        with start_span("rag.parent_preload", tracer_name="notebook_clone.rag") as preload_span:
            preloaded = await preload_parent_context(
                db,
                rerank_result.chunks,
                notebook_id=ctx.notebook_id,
            )
            if preload_span is not None:
                preload_span.set_attribute("rag.parent_count", len(preloaded.parents))
        observe_rag_stage("parent_preload", time.perf_counter() - t_preload_start)

        if not preloaded.parents and not ctx.has_attachments:
            ttft_sec = time.perf_counter() - overall_start
            ttft_ms = round(ttft_sec * 1000)
            observe_rag_stage("ttft", ttft_sec)
            refusal_text = GROUNDED_REFUSAL_MESSAGE
            yield f"event: token\ndata: {json.dumps({'text': refusal_text})}\n\n"
            total_sec = time.perf_counter() - overall_start
            total_ms = round(total_sec * 1000)
            observe_rag_stage("total", total_sec)
            record_rag_query(intent.value, "refused")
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
            log.warning(
                "rag_query_completed",
                query_id=query_id,
                status="refused",
                llm_invoked=False,
                evidence_reason="no_parent_context",
                total_ms=total_ms,
            )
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

        async for event in self._stream_llm_and_persist(
            db,
            ctx,
            query_id=query_id,
            intent=intent,
            root_span=root_span,
            overall_start=overall_start,
            preloaded=preloaded,
            image_data_uris=image_data_uris,
            retrieval_ms=retrieval_ms,
            rerank_ms=rerank_ms,
            query_hash=query_hash,
        ):
            yield event

    async def _stream_llm_and_persist(
        self,
        db: AsyncSession,
        ctx: ChatSessionContext,
        *,
        query_id: str,
        intent: QueryIntent,
        root_span: Any,
        overall_start: float,
        preloaded: PreloadedContext,
        image_data_uris: list[str],
        retrieval_ms: int,
        rerank_ms: int,
        query_hash: str | None,
    ) -> AsyncIterator[str]:
        """Build XML/multimodal prompt, stream LLM tokens, verify citations, and persist."""
        # 13. Build injection-resistant XML / multimodal prompt
        with start_span("rag.prompt_build", tracer_name="notebook_clone.rag") as prompt_span:
            built_prompt = self.prompt_builder.build_prompt(
                ctx.question,
                parents=preloaded.parents,
                history=ctx.history[-6:],
                image_data_uris=image_data_uris or None,
            )
            source_context_tokens = sum(parent.token_count for parent in preloaded.parents)
            prompt_tokens = self.llm_gateway.count_prompt_tokens(built_prompt.messages)
            if prompt_span is not None:
                prompt_span.set_attribute("rag.prompt_tokens", prompt_tokens)
        log.info(
            "rag_context_built",
            query_id=query_id,
            expanded_parent_chunks=len(preloaded.parents),
            source_context_tokens=source_context_tokens,
            prompt_tokens=prompt_tokens,
            attached_images=len(image_data_uris),
        )

        # 14. Stream tokens from LLM Gateway & verify sentence-level citations
        first_token = True
        ttft_ms = 0
        llm_start = time.perf_counter()
        sentence_buffer = SentenceBuffer()
        persisted_citations: list[dict[str, Any]] = []
        sse_citations: list[dict[str, Any]] = []
        verify_citations = bool(preloaded.parents)

        try:
            log.info("llm_generation_started", query_id=query_id, llm_invoked=True)
            streamer = await self.llm_gateway.stream(built_prompt.messages)
            async for token in streamer:
                if first_token:
                    ttft_sec = time.perf_counter() - overall_start
                    ttft_ms = round(ttft_sec * 1000)
                    observe_rag_stage("ttft", ttft_sec)
                    if root_span is not None:
                        root_span.add_event("rag.first_token", {"rag.ttft_ms": ttft_ms})
                        root_span.set_attribute("rag.ttft_ms", ttft_ms)
                    first_token = False
                yield f"event: token\ndata: {json.dumps({'text': token})}\n\n"

                if verify_citations:
                    completed_sentences = sentence_buffer.append(token)
                    for sentence in completed_sentences:
                        t_cit_start = time.perf_counter()
                        try:
                            verify_results = self.citation_verifier.verify_sentence(
                                sentence,
                                preloaded,
                            )
                        except Exception as exc:
                            log.exception(
                                "citation_verification_failed",
                                query_id=query_id,
                                error_type=type(exc).__name__,
                            )
                            continue
                        observe_rag_stage("citation_verify", time.perf_counter() - t_cit_start)
                        for res in verify_results:
                            sse_payload = res.to_sse_payload()
                            yield f"event: citation_verify\ndata: {json.dumps(sse_payload)}\n\n"
                            sse_citations.append(sse_payload)
                            persisted_citations.append(res.to_db_dict())

            if verify_citations:
                trailing_sentences = sentence_buffer.flush()
                for sentence in trailing_sentences:
                    t_cit_start = time.perf_counter()
                    try:
                        verify_results = self.citation_verifier.verify_sentence(
                            sentence,
                            preloaded,
                        )
                    except Exception as exc:
                        log.exception(
                            "citation_verification_failed",
                            query_id=query_id,
                            error_type=type(exc).__name__,
                        )
                        continue
                    observe_rag_stage("citation_verify", time.perf_counter() - t_cit_start)
                    for res in verify_results:
                        sse_payload = res.to_sse_payload()
                        yield f"event: citation_verify\ndata: {json.dumps(sse_payload)}\n\n"
                        sse_citations.append(sse_payload)
                        persisted_citations.append(res.to_db_dict())
        except Exception as exc:
            log.exception(
                "llm_stream_error",
                query_id=query_id,
                error_type=type(exc).__name__,
            )
            err_text = (
                "\n\n[LLM Service Notice: Unable to generate a response. "
                "Please verify the configured LLM provider and connectivity.]"
            )
            yield f"event: token\ndata: {json.dumps({'text': err_text})}\n\n"

            total_sec = time.perf_counter() - overall_start
            total_ms = round(total_sec * 1000)
            observe_rag_stage("total", total_sec)
            record_rag_query(intent.value, "error")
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
            log.error(
                "rag_query_completed",
                query_id=query_id,
                status="generation_error",
                llm_invoked=True,
                llm_latency_ms=round((time.perf_counter() - llm_start) * 1000),
                total_ms=total_ms,
            )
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
                "error": "llm_generation_failed",
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
            return

        if first_token:
            ttft_sec = time.perf_counter() - overall_start
            ttft_ms = round(ttft_sec * 1000)
            observe_rag_stage("ttft", ttft_sec)

        total_sec = time.perf_counter() - overall_start
        total_ms = round(total_sec * 1000)
        observe_rag_stage("total", total_sec)
        record_rag_query(intent.value, "answered")
        verified_count = sum(1 for citation in persisted_citations if citation.get("verified"))
        unverified_count = len(persisted_citations) - verified_count
        record_rag_citations(verified=True, count=verified_count)
        record_rag_citations(verified=False, count=unverified_count)
        if root_span is not None:
            root_span.set_attribute("rag.outcome", "answered")
            root_span.set_attribute("rag.citation_count", len(persisted_citations))
            root_span.set_attribute("rag.verified_citation_count", verified_count)
            root_span.set_attribute("rag.total_ms", total_ms)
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
        log.info(
            "llm_generation_completed",
            query_id=query_id,
            llm_invoked=True,
            llm_latency_ms=round((time.perf_counter() - llm_start) * 1000),
            prompt_tokens=llm_usage.input_tokens,
            completion_tokens=llm_usage.output_tokens,
            cost_usd=round(llm_usage.cost_usd, 6),
            pricing_known=llm_usage.pricing_known,
        )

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
        if query_hash is not None:
            await self.query_cache.set(
                ctx.notebook_id,
                ctx.notebook_version,
                query_hash,
                CachedQueryResult(
                    answer_text=streamer.accumulated_text,
                    sse_citations=sse_citations,
                    db_citations=persisted_citations,
                    prompt_tokens=llm_usage.input_tokens,
                    completion_tokens=llm_usage.output_tokens,
                    original_cost_usd=round(llm_usage.cost_usd, 6),
                    status="answered",
                    cached_at=now_iso_utc(),
                ),
            )
        log.info(
            "rag_query_completed",
            query_id=query_id,
            status="answered",
            llm_invoked=True,
            citation_count=len(persisted_citations),
            verified_citation_count=sum(
                1 for citation in persisted_citations if citation.get("verified")
            ),
            prompt_tokens=llm_usage.input_tokens,
            completion_tokens=llm_usage.output_tokens,
            total_ms=total_ms,
        )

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
