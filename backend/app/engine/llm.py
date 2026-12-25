"""Model access. One small client covers OpenAI and every OpenAI-compatible endpoint."""

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from typing import Any, Protocol

import httpx2
from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.models import EMBEDDING_DIM


class LLMError(Exception):
    """retryable is False when trying again cannot help, such as a rejected API key."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ToolRequest:
    id: str
    name: str
    arguments: str


@dataclass
class LLMReply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    tool_calls: list[ToolRequest] = field(default_factory=list)


@dataclass
class LLMRequest:
    purpose: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] = field(default_factory=list)
    json_mode: bool = False
    model: str | None = None
    timeout: float = 120.0
    # The same material as `messages`, unformatted. Only the demo provider reads it.
    facts: dict[str, Any] = field(default_factory=dict)


class LLM(Protocol):
    def complete(self, request: LLMRequest) -> LLMReply: ...


def _post(path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    settings = get_settings()
    try:
        response = httpx2.post(
            settings.llm_base_url.rstrip("/") + path,
            json=body,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            timeout=timeout,
        )
    except httpx2.HTTPError as error:
        raise LLMError(f"Could not reach the model provider ({type(error).__name__})") from error
    if response.status_code != 200:
        retryable = response.status_code in (408, 409, 429) or response.status_code >= 500
        raise LLMError(f"The model provider answered HTTP {response.status_code}", retryable)
    try:
        return response.json()
    except ValueError as error:
        raise LLMError("The model provider sent an unreadable answer") from error


class OpenAICompatibleLLM:
    def complete(self, request: LLMRequest) -> LLMReply:
        body: dict[str, Any] = {
            "model": request.model or get_settings().llm_model,
            "messages": request.messages,
        }
        if request.tools:
            body["tools"] = [{"type": "function", "function": t} for t in request.tools]
        if request.json_mode:
            body["response_format"] = {"type": "json_object"}
        data = _post("/chat/completions", body, request.timeout)
        try:
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            return LLMReply(
                text=message.get("content") or "",
                model=body["model"],
                input_tokens=usage.get("prompt_tokens", 0),
                output_tokens=usage.get("completion_tokens", 0),
                tool_calls=[
                    ToolRequest(c["id"], c["function"]["name"], c["function"]["arguments"])
                    for c in message.get("tool_calls") or []
                ],
            )
        except (KeyError, IndexError, TypeError) as error:
            raise LLMError("The model provider sent an unexpected answer") from error


@lru_cache
def get_llm() -> LLM:
    if get_settings().llm_provider == "openai":
        return OpenAICompatibleLLM()
    from app.engine.demo_llm import DemoLLM

    return DemoLLM()


def parse_json[T: BaseModel](text: str, schema: type[T]) -> T:
    """Read a JSON answer, tolerating a Markdown code fence around it."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        return schema.model_validate_json(match.group(0) if match else text)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'answer'}: {e['msg']}" for e in error.errors()[:5]
        )
        raise LLMError(f"The model's answer did not match the schema ({problems})") from error


def schema_prompt(schema: type[BaseModel]) -> str:
    return "Answer with one JSON object that matches this JSON Schema:\n" + json.dumps(
        schema.model_json_schema()
    )


def price(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    if model == "demo":
        return Decimal(0)
    rates = get_settings().model_pricing.get(model)
    if rates is None:
        return None
    cost = input_tokens * rates.input + output_tokens * rates.output
    return Decimal(str(cost)) / Decimal(1_000_000)


# --- Embeddings ---------------------------------------------------------------------------

LOCAL_EMBEDDING = "local-hash-v1"
_STOPWORDS = frozenset(
    "a an and are as at be by can do for from has have how in is it its of on or that the "
    "their this to was were what when which who will with you your".split()
)


def words(text: str) -> list[str]:
    """Lower-cased content words with a light plural/verb stem."""
    found = (w for w in re.findall(r"\w+", text.lower()) if w not in _STOPWORDS)
    return [re.sub(r"(?<=\w{3})(ing|ed|es|s)$", "", w) for w in found]


def _local_embedding(text: str) -> list[float]:
    """Hashed bag of words. It matches shared vocabulary, not meaning, but needs no key."""
    vector = [0.0] * EMBEDDING_DIM
    for word in words(text):
        digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
        vector[int.from_bytes(digest[:4]) % EMBEDDING_DIM] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        vector[0], norm = 1.0, 1.0  # cosine distance is undefined for a zero vector
    return [v / norm for v in vector]


def embedding_model() -> str:
    settings = get_settings()
    return settings.embedding_model if settings.embedding_provider == "openai" else LOCAL_EMBEDDING


def embed(texts: list[str]) -> list[list[float]]:
    settings = get_settings()
    if settings.embedding_provider == "local":
        return [_local_embedding(t) for t in texts]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 64):
        body = {
            "model": settings.embedding_model,
            "input": texts[start : start + 64],
            "dimensions": EMBEDDING_DIM,
        }
        data = _post("/embeddings", body, 60)
        vectors += [row["embedding"] for row in sorted(data["data"], key=lambda r: r["index"])]
    return vectors
