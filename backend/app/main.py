import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from app.api.auth_routes import router as auth_router
from app.api.routes import router
from app.config import settings
from app.core.limiter import limiter
from app.core.logging_config import setup_logging, setup_sentry
from app.database.connection import Base, engine
import app.database.models  # ensure models are registered with Base

setup_logging()
setup_sentry()

logger = logging.getLogger(__name__)

# Create database tables automatically (safe for serverless read-only environments)
try:
    Base.metadata.create_all(bind=engine)
    # Lightweight compatibility migration for existing local SQLite/early
    # PostgreSQL databases. Full deployments should use Alembic, but an old
    # local DB must not make chat fail merely because analysis_data was added.
    inspector = inspect(engine)
    chat_columns = {column["name"] for column in inspector.get_columns("chat_messages")}
    if "analysis_data" not in chat_columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE chat_messages ADD COLUMN analysis_data JSON"))
    dataset_columns = {column["name"] for column in inspector.get_columns("datasets")}
    with engine.begin() as connection:
        if "csv_content" not in dataset_columns:
            connection.execute(text("ALTER TABLE datasets ADD COLUMN csv_content TEXT"))
        if "preview_json" not in dataset_columns:
            connection.execute(text("ALTER TABLE datasets ADD COLUMN preview_json JSON"))
except Exception as exc:
    logger.warning("Database schema initialization warning: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ───────────────────────────────────────────────────────────────
    from app.core.upstash_client import get_redis, get_vector
    redis = get_redis()
    vector = get_vector()
    logger.info(
        "InsightForge started | Redis(L1)=%s | Vector(L2)=%s",
        "✓ connected" if redis else "✗ disabled (fallback to in-process dict)",
        "✓ connected" if vector else "✗ disabled (RAG retrieval inactive)",
    )
    yield
    # ── Shutdown (no-op for now) ──────────────────────────────────────────────


app = FastAPI(title=settings.app_name, version='1.0.0', lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Universal CORS configuration for Vercel preview URLs, production domains, and local dev
cors_origins_list = [o.strip() for o in settings.cors_origins.split(',') if o.strip()]
allow_all_origins = not cors_origins_list or '*' in cors_origins_list

if settings.jwt_secret == "insightforge-insecure-dev-secret-replace-in-production":
    logger.warning("Using default insecure JWT_SECRET; set JWT_SECRET in production environment variables.")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[] if allow_all_origins else cors_origins_list,
    allow_origin_regex=(
        r"^https?://.*"
        if allow_all_origins
        else r"^https://[a-zA-Z0-9-]+\.vercel\.app$|^http://(localhost|127\.0\.0\.1)(:\d+)?$"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix='/api/auth', tags=['auth'])
app.include_router(router, prefix='/api')

@app.get('/health')
def health():
    return {'status': 'ok'}
