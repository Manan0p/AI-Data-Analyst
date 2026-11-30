"""
3-layer ConversationMemory for InsightForge.

Layer 1 — Upstash Redis List  (hot, fast, last N turns, TTL-bounded)
Layer 2 — Upstash Vector Index (semantic RAG retrieval of past turns)
Layer 3 — SQLite / Postgres    (cold full history, source of truth)

Graceful degradation: if Upstash is not configured every operation
falls through to the in-process dict + SQLite path so the app works
without any Redis credentials.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import defaultdict
from typing import Optional

from app.database.connection import SessionLocal
from app.database.models import ChatMessageModel, ChatSessionModel
from sqlalchemy import inspect, text

logger = logging.getLogger(__name__)


# ── helpers ───────────────────────────────────────────────────────────────────

def _redis_key(session_id: str, owner_id: str | None = None) -> str:
    return f"chat:turns:{owner_id or 'anonymous'}:{session_id}"

def _query_cache_key(dataset_id: str, query: str, owner_id: str | None = None) -> str:
    cleaned = (query or "").strip().lower()
    h = hashlib.sha256(f"{dataset_id}:{cleaned}".encode("utf-8")).hexdigest()[:16]
    return f"cache:analytics:{owner_id or 'anonymous'}:{dataset_id}:{h}"

def _profile_cache_key(dataset_id: str, owner_id: str | None = None) -> str:
    return f"cache:profile:{owner_id or 'anonymous'}:{dataset_id}"

def _vector_namespace(session_id: str, owner_id: str | None = None) -> str:
    """Upstash Vector uses a flat namespace; prefix with session id."""
    return f"{owner_id or 'anonymous'}:{session_id}"


# ── ConversationMemory ────────────────────────────────────────────────────────

class ConversationMemory:
    def __init__(self):
        # In-process fallback (used when Upstash is absent)
        self._cache: dict[str, list[dict[str, object]]] = defaultdict(list)

    # ── private helpers ───────────────────────────────────────────────────────

    def _redis(self):
        from app.core.upstash_client import get_redis
        return get_redis()

    def _vector(self):
        from app.core.upstash_client import get_vector
        return get_vector()

    def _settings(self):
        from app.config import settings
        return settings

    _analysis_data_supported: bool | None = None

    @classmethod
    def _supports_analysis_data(cls) -> bool:
        if cls._analysis_data_supported is not None:
            return cls._analysis_data_supported
        try:
            from app.database.connection import engine
            cls._analysis_data_supported = "analysis_data" in {
                column["name"] for column in inspect(engine).get_columns("chat_messages")
            }
            return cls._analysis_data_supported
        except Exception:
            return False

    # ── public API ────────────────────────────────────────────────────────────


    # ── Analytical & Profile Caching Layer (Redis L1) ───────────────────────

    def get_query_cache(self, dataset_id: str, query: str, owner_id: str | None = None) -> dict | None:
        """Retrieve precomputed analytical query result from Redis cache."""
        cfg = self._settings()
        if not getattr(cfg, "enable_analytical_cache", True):
            return None
        redis = self._redis()
        if not redis:
            return None
        try:
            key = _query_cache_key(dataset_id, query, owner_id)
            raw = redis.get(key)
            if raw:
                data = json.loads(raw)
                logger.info("Analytical cache HIT for dataset=%s query_len=%d", dataset_id, len(query))
                return data
        except Exception as exc:
            logger.debug("Redis analytical cache get failed: %s", exc)
        return None

    def set_query_cache(self, dataset_id: str, query: str, result: dict, owner_id: str | None = None, ttl: int | None = None) -> None:
        """Cache executed analytical query result in Redis with TTL."""
        cfg = self._settings()
        if not getattr(cfg, "enable_analytical_cache", True):
            return
        redis = self._redis()
        if not redis or not result:
            return
        try:
            key = _query_cache_key(dataset_id, query, owner_id)
            expire_sec = ttl or getattr(cfg, "redis_analytics_cache_ttl_seconds", 3600)
            redis.set(key, json.dumps(result), ex=expire_sec)
        except Exception as exc:
            logger.debug("Redis analytical cache set failed: %s", exc)

    def get_profile_cache(self, dataset_id: str, owner_id: str | None = None) -> dict | None:
        """Retrieve cached dataset profile summary from Redis."""
        redis = self._redis()
        if not redis:
            return None
        try:
            key = _profile_cache_key(dataset_id, owner_id)
            raw = redis.get(key)
            if raw:
                return json.loads(raw)
        except Exception as exc:
            logger.debug("Redis profile cache get failed: %s", exc)
        return None

    def set_profile_cache(self, dataset_id: str, profile: dict, owner_id: str | None = None, ttl: int | None = None) -> None:
        """Cache dataset profile summary in Redis."""
        redis = self._redis()
        if not redis or not profile:
            return
        try:
            key = _profile_cache_key(dataset_id, owner_id)
            cfg = self._settings()
            expire_sec = ttl or getattr(cfg, "redis_analytics_cache_ttl_seconds", 3600)
            redis.set(key, json.dumps(profile), ex=expire_sec)
        except Exception as exc:
            logger.debug("Redis profile cache set failed: %s", exc)

    def add(
        self,
        session_id: str,
        role: str,
        content: str,
        owner_id: str | None = None,
        dataset_id: str | None = None,
        analysis_data: dict | None = None,
    ) -> None:
        """Persist a chat turn across all three layers."""
        turn: dict[str, object] = {"role": role, "content": content}
        if analysis_data:
            turn["analysis"] = analysis_data

        cfg = self._settings()

        # ── Layer 3: SQLite persist ───────────────────────────────────────────
        db = SessionLocal()
        try:
            session_rec = db.query(ChatSessionModel).filter(
                ChatSessionModel.id == session_id,
                ChatSessionModel.owner_id == owner_id,
            ).first()
            if not session_rec:
                session_rec = ChatSessionModel(
                    id=session_id,
                    owner_id=owner_id,
                    dataset_id=dataset_id,
                )
                db.add(session_rec)
                db.flush()

            if self._supports_analysis_data():
                db.add(ChatMessageModel(
                    session_id=session_id,
                    role=role,
                    content=content,
                    analysis_data=analysis_data,
                ))
            else:
                db.execute(text(
                    "INSERT INTO chat_messages (session_id, role, content, created_at) "
                    "VALUES (:session_id, :role, :content, CURRENT_TIMESTAMP)"
                ), {"session_id": session_id, "role": role, "content": content})
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Failed to persist chat message to DB: %s", exc)
        finally:
            db.close()

        # ── Layer 1: Upstash Redis List ───────────────────────────────────────
        redis = self._redis()
        cache_key = f"{owner_id or 'anonymous'}:{session_id}"
        key = _redis_key(session_id, owner_id)
        if redis:
            try:
                redis.rpush(key, json.dumps(turn))
                # Keep only the last N turns
                redis.ltrim(key, -cfg.chat_context_window, -1)
                redis.expire(key, cfg.redis_chat_ttl_seconds)
            except Exception as exc:
                logger.warning("Upstash Redis write failed: %s", exc)
        else:
            # In-process fallback
            self._cache[cache_key].append(turn)
            self._cache[cache_key] = self._cache[cache_key][-cfg.chat_context_window:]

        # ── Layer 2: Upstash Vector upsert ────────────────────────────────────
        vector_client = self._vector()
        if vector_client and content.strip():
            try:
                from app.memory.embeddings import embedding_service
                embedding = embedding_service.embed(content)
                if embedding:
                    vector_id = f"{session_id}:{str(uuid.uuid4())}"
                    vector_client.upsert(
                        vectors=[{
                            "id": vector_id,
                            "vector": embedding,
                            "metadata": {
                                "session_id": session_id,
                                "owner_id": owner_id,
                                "role": role,
                                "content": content,
                            },
                        }]
                    )
            except Exception as exc:
                logger.warning("Upstash Vector upsert failed: %s", exc)

    def get(self, session_id: str, owner_id: str | None = None, dataset_id: str | None = None) -> list[dict]:
        """Return recent turns for *session_id* (L1 → L3 fallback chain)."""
        cfg = self._settings()
        redis = self._redis()

        # ── L1: Try Upstash Redis ─────────────────────────────────────────────
        if redis:
            try:
                raw = redis.lrange(_redis_key(session_id, owner_id), 0, -1)
                if raw:
                    return [json.loads(r) for r in raw]
            except Exception as exc:
                logger.warning("Upstash Redis read failed: %s", exc)

        # ── In-process fallback ───────────────────────────────────────────────
        cache_key = f"{owner_id or 'anonymous'}:{session_id}"
        if cache_key in self._cache and self._cache[cache_key]:
            return self._cache[cache_key]

        # ── L3: SQLite cold load ──────────────────────────────────────────────
        db = SessionLocal()
        try:
            messages = []
            if self._supports_analysis_data():
                records = (
                    db.query(ChatMessageModel)
                    .join(ChatSessionModel, ChatSessionModel.id == ChatMessageModel.session_id)
                    .filter(ChatMessageModel.session_id == session_id, ChatSessionModel.owner_id == owner_id)
                    .order_by(ChatMessageModel.created_at.asc(), ChatMessageModel.id.asc())
                    .all()
                )
                for m in records[-cfg.chat_context_window:]:
                    item = {"role": m.role, "content": m.content}
                    if m.analysis_data:
                        item["analysis"] = m.analysis_data
                    messages.append(item)
            else:
                records = db.execute(text(
                    "SELECT m.role, m.content FROM chat_messages m "
                    "JOIN chat_sessions s ON s.id = m.session_id "
                    "WHERE m.session_id = :session_id "
                    "AND (s.owner_id = :owner_id OR (s.owner_id IS NULL AND :owner_id IS NULL)) "
                    "ORDER BY m.created_at ASC, m.id ASC"
                ), {"session_id": session_id, "owner_id": owner_id}).mappings().all()
                messages = [{"role": row["role"], "content": row["content"]} for row in records[-cfg.chat_context_window:]]

            # Back-fill Redis so next request is fast
            if redis and messages:
                try:
                    key = _redis_key(session_id, owner_id)
                    for m in messages:
                        redis.rpush(key, json.dumps(m))
                    redis.ltrim(key, -cfg.chat_context_window, -1)
                    redis.expire(key, cfg.redis_chat_ttl_seconds)
                except Exception:
                    pass

            self._cache[cache_key] = messages
            return messages
        except Exception as exc:
            logger.warning("Failed to load chat history from DB: %s", exc)
            return self._cache.get(cache_key, [])
        finally:
            db.close()

    def get_relevant(
        self,
        session_id: str,
        query: str,
        top_k: int | None = None,
        owner_id: str | None = None,
    ) -> list[dict]:
        """
        Semantic RAG retrieval: return the *top_k* past turns most relevant
        to *query* via Upstash Vector KNN search.

        Returns [] if Upstash Vector is not configured or embedding fails.
        """
        if not query.strip():
            return []

        cfg = self._settings()
        k = top_k if top_k is not None else cfg.rag_top_k
        vector_client = self._vector()

        if not vector_client:
            return []

        try:
            from app.memory.embeddings import embedding_service
            query_embedding = embedding_service.embed(query)
            if not query_embedding:
                return []

            results = vector_client.query(
                vector=query_embedding,
                top_k=k,
                include_metadata=True,
                filter=f'session_id = "{session_id}" AND owner_id = "{owner_id}"',
            )

            relevant: list[dict] = []
            for r in results:
                meta = r.metadata or {}
                if meta.get("session_id") == session_id and meta.get("owner_id") == owner_id and meta.get("content"):
                    relevant.append({
                        "role": meta.get("role", "user"),
                        "content": meta["content"],
                    })
            return relevant
        except Exception as exc:
            logger.warning("Upstash Vector query failed: %s", exc)
            return []

    def clear(self, session_id: str | None = None, owner_id: str | None = None) -> None:
        """Clear chat history from all layers."""
        redis = self._redis()
        vector_client = self._vector()

        # ── Layer 3: SQLite ───────────────────────────────────────────────────
        db = SessionLocal()
        try:
            if session_id:
                session_rec = db.query(ChatSessionModel).filter(
                    ChatSessionModel.id == session_id,
                    ChatSessionModel.owner_id == owner_id,
                ).first()
                if session_rec:
                    db.query(ChatMessageModel).filter(
                        ChatMessageModel.session_id == session_id,
                    ).delete()
                    db.delete(session_rec)
                self._cache.pop(f"{owner_id or 'anonymous'}:{session_id}", None)
            else:
                db.query(ChatMessageModel).delete()
                db.query(ChatSessionModel).delete()
                self._cache.clear()
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Failed to clear chat memory from DB: %s", exc)
        finally:
            db.close()

        # ── Layer 1: Upstash Redis ────────────────────────────────────────────
        if redis and session_id:
            try:
                redis.delete(_redis_key(session_id, owner_id))
            except Exception as exc:
                logger.warning("Failed to delete Redis key: %s", exc)

        # ── Layer 2: Upstash Vector ───────────────────────────────────────────
        # Note: Upstash Vector supports namespace-level delete or filter delete.
        if vector_client and session_id:
            try:
                # Delete all vectors for this session using metadata filter
                vector_client.delete(filter=f'session_id = "{session_id}" AND owner_id = "{owner_id}"')
            except Exception as exc:
                logger.warning("Failed to delete Upstash Vector namespace: %s", exc)


# Module-level singleton
memory = ConversationMemory()
