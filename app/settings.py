"""Validated configuration. Environment (.env) for infrastructure and secrets, Neo4j for user settings."""
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


_load_dotenv()

STRATEGIES = {
    "auto": "Looks at each document and picks the method that suits it: sections, tables, code, slides or long text.",
    "structure": "Packs blocks inside their section and never splits a table row. Good default.",
    "fixed": "Cuts every N characters, ignoring meaning.",
    "recursive": "Cuts at the largest separator that fits: paragraph, line, sentence, word.",
    "token": "Cuts every N model tokens.",
    "sentence": "Packs whole sentences up to the token limit.",
    "paragraph": "Packs whole paragraphs up to the token limit.",
    "semantic": "Starts a new chunk where the topic shifts, measured with embeddings.",
    "markdown": "One chunk per heading, split only if too long.",
    "page": "One chunk per page, slide or sheet, split only if too long.",
    "parent_child": "Searches small chunks and gives the model their larger parent.",
    "sliding": "Overlapping windows of sentences.",
    "hierarchical": "Indexes sections, paragraphs and sentences, and merges siblings into their parent.",
    "table": "Tables as row groups and single rows with headers repeated. Text as in structure.",
    "code": "Code split at functions and classes. Text as in structure.",
}
EMBED_MODELS = {"BAAI/bge-small-en-v1.5": 384, "sentence-transformers/all-MiniLM-L6-v2": 384,
                "snowflake/snowflake-arctic-embed-xs": 384, "BAAI/bge-base-en-v1.5": 768}
RERANK_MODELS = ["Xenova/ms-marco-MiniLM-L-6-v2", "Xenova/ms-marco-MiniLM-L-12-v2", "BAAI/bge-reranker-base"]
METHODS = ("vector", "bm25", "exact", "graph")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChunkConfig(Strict):
    strategy: Literal[tuple(STRATEGIES)] = "auto"
    size: int = Field(180, ge=20, le=2000, description="Tokens, or characters for fixed and recursive")
    overlap: int = Field(30, ge=0, le=500)
    parent_size: int = Field(450, ge=50, le=2000)
    window: int = Field(4, ge=1, le=20, description="Sentences per sliding window")
    stride: int = Field(2, ge=1, le=20)
    semantic_percentile: int = Field(80, ge=50, le=99)
    separators: list[str] = ["\n\n", "\n", ". ", " "]
    contextual: bool = Field(True, description="Embed each chunk together with its document title and section path")
    embed_model: Literal[tuple(EMBED_MODELS)] = "BAAI/bge-small-en-v1.5"

    @model_validator(mode="after")
    def _check(self):
        if self.overlap >= self.size:
            raise ValueError("overlap must be smaller than size")
        if self.strategy == "parent_child" and self.parent_size <= self.size:
            raise ValueError("parent_size must be larger than size")
        if self.stride > self.window:
            raise ValueError("stride must not exceed window, or sentences would be skipped")
        if not all(self.separators):
            raise ValueError("separators must not be empty strings")
        return self


class Filters(Strict):
    collection: str | None = None
    documents: list[str] = []
    types: list[str] = []
    page_from: int | None = None
    page_to: int | None = None


class RetrievalConfig(Strict):
    methods: list[Literal[METHODS]] = list(METHODS)
    depth: int = Field(30, ge=1, le=200, description="Candidates per method")
    fusion: Literal["rrf", "weighted"] = "rrf"
    rrf_k: int = Field(60, ge=1, le=500)
    weights: dict[Literal[METHODS], float] = {"vector": 1.0, "bm25": 1.0, "exact": 0.5, "graph": 0.5}
    reranker: Literal["none", "cross-encoder", "blend"] = "blend"
    rerank_model: Literal[tuple(RERANK_MODELS)] = RERANK_MODELS[0]
    rerank_pool: int = Field(16, ge=1, le=100)
    decompose: bool = True
    multi_hop: bool = True
    dedup: float = Field(0.85, ge=0.3, le=1.0, description="Drop a passage this similar (word overlap) to a better one")
    mmr: float = Field(0.0, ge=0, le=1, description="0 ranks by relevance only, higher favours diversity")
    top_k: int = Field(6, ge=1, le=50)
    context_local: int = Field(600, ge=100, le=12000, description="Tokens a model on this computer gets to read. More is slower: a laptop processor reads about 20 to 40 a second")
    context_online: int = Field(3000, ge=100, le=30000, description="Tokens an online model gets to read")
    filters: Filters = Filters()

    @model_validator(mode="after")
    def _check(self):
        if not self.methods:
            raise ValueError("choose at least one retrieval method")
        if any(w < 0 for w in self.weights.values()):
            raise ValueError("weights must not be negative")
        return self


class AppSettings(Strict):
    chunking: ChunkConfig = ChunkConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    provider: str = Field("", description="Model provider; empty means showing the best passages without a written answer")
    model: str = Field("", max_length=200)
    base_url: str = Field("", max_length=300, description="Only for custom OpenAI-compatible endpoints")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
    vision_model: str = Field(os.getenv("VISION_MODEL", ""), description="Ollama vision model for image descriptions; empty turns them off")
    ocr: Literal["auto", "always", "off"] = "auto"
    ocr_dpi: int = Field(200, ge=100, le=400)

    @model_validator(mode="after")
    def _check(self):
        if not self.ollama_url.startswith(("http://", "https://")):
            raise ValueError("ollama_url must start with http:// or https://")
        if self.provider:
            from .providers import PROVIDERS
            if self.provider not in PROVIDERS:
                raise ValueError("unknown provider")
            if not self.model:
                raise ValueError("choose a model")
            if self.provider == "custom" and not self.base_url.startswith(("http://", "https://")):
                raise ValueError("the endpoint address must start with http:// or https://")
        return self


def _known(model, data):
    """Settings saved by an older version keep everything that still exists."""
    out = {}
    for k, v in data.items():
        if f := model.model_fields.get(k):
            out[k] = _known(f.annotation, v) if isinstance(v, dict) and isinstance(f.annotation, type) and issubclass(f.annotation, BaseModel) else v
    return out


_cache: AppSettings | None = None


def get_settings() -> AppSettings:
    global _cache
    if _cache is None:
        from .db import run
        row = run("MATCH (s:Settings {id:'app'}) RETURN s.json AS j")
        try:
            _cache = AppSettings(**_known(AppSettings, json.loads(row[0]["j"]))) if row else AppSettings()
        except ValueError:
            _cache = AppSettings()
    return _cache


def save_settings(s: AppSettings):
    global _cache
    from .db import run
    run("MERGE (s:Settings {id:'app'}) SET s.json=$j, s.updated=datetime()", j=s.model_dump_json())
    _cache = s


def stable_json(model) -> str:
    return json.dumps(model.model_dump(mode="json"), sort_keys=True)
