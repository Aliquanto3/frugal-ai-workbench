"""`ChatRequest.response_schema` (AD-8) : chaque adaptateur transmet le schéma et rend une sortie
structurée validée. Faux clients : Ollama et fournisseurs cloud simulés, aucun réseau."""

from __future__ import annotations

import copy

import pytest

from frugal_ai_workbench.errors import ProviderError, build_envelope
from frugal_ai_workbench.evaluation import prompts
from frugal_ai_workbench.evaluation.judge import JUDGE_SCHEMA
from frugal_ai_workbench.inference.scenarios import SCENARIOS
from frugal_ai_workbench.models.anthropic import AnthropicChatModel, anthropic_schema
from frugal_ai_workbench.models.mistral import MistralChatModel
from frugal_ai_workbench.models.ollama import OllamaChatModel
from frugal_ai_workbench.models.openai_compat import OpenAICompatChatModel
from frugal_ai_workbench.models.port import ChatMessage, ChatRequest, Done, ModelRef, TextDelta
from frugal_ai_workbench.models.structured import parse_structured, schema_errors

from ..fake_cloud import (
    FAKE_KEYS,
    FakeCloud,
    Plan,
    anthropic_blocks_stream,
    anthropic_stream,
    chat_stream,
    mistral_stream,
)
from ..fake_ollama import FakeOllama
from ..fake_ollama import Plan as OllamaPlan
from ..fake_ollama import final, part

SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "reason": {"type": "string"},
    },
    "required": ["score", "reason"],
    "additionalProperties": False,
}
GOOD = '{"score": 80, "reason": "clair"}'
REQUEST = ChatRequest(
    [ChatMessage("user", "Note cette réponse.")], response_schema=SCHEMA, temperature=0.0
)


async def collect(model):
    return [chunk async for chunk in model.stream(REQUEST)]


def answer(chunks) -> str:
    return "".join(c.text for c in chunks if isinstance(c, TextDelta) and c.channel == "answer")


def cloud_model(provider: str, tag: str, fake: FakeCloud):
    ref = ModelRef(tag, provider, "cloud", "chat")
    cls = {
        "openai": OpenAICompatChatModel,
        "groq": OpenAICompatChatModel,
        "anthropic": AnthropicChatModel,
        "mistral": MistralChatModel,
    }[provider]
    return cls(ref, FAKE_KEYS[provider], http_client=fake.client)


# --- le validateur ----------------------------------------------------------------------------


def test_parse_structured_accepts_valid_json_even_in_a_markdown_fence():
    assert parse_structured(GOOD, SCHEMA) == {"score": 80, "reason": "clair"}
    assert parse_structured(f"```json\n{GOOD}\n```", SCHEMA)["score"] == 80


@pytest.mark.parametrize(
    "text",
    [
        "pas du json",
        '{"score": 80}',  # champ requis absent
        '{"score": "80", "reason": "x"}',  # mauvais type
        '{"score": 101, "reason": "x"}',  # hors bornes
        '{"score": true, "reason": "x"}',  # un booléen n'est pas un entier
        '{"score": 5, "reason": "x", "extra": 1}',  # champ non prévu
        "[1, 2]",
    ],
)
def test_parse_structured_rejects_invalid_output(text):
    with pytest.raises(ProviderError) as exc:
        parse_structured(text, SCHEMA)
    assert exc.value.code == "invalid_output"


def test_schema_errors_covers_enum_and_items():
    schema = {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}
    assert schema_errors(["a", "b"], schema) == []
    assert schema_errors(["a", "c"], schema)


# --- Ollama : `format` ---------------------------------------------------------------------------


def ollama_model(server: FakeOllama) -> OllamaChatModel:
    return OllamaChatModel(ModelRef("qwen2.5:1.5b", "ollama", "local", "chat"), server.client())


async def test_ollama_passes_the_schema_as_format_and_returns_the_validated_json():
    server = FakeOllama(
        loaded=["qwen2.5:1.5b"], plans=[OllamaPlan([part(GOOD[:12]), part(GOOD[12:]), final()])]
    )
    chunks = await collect(ollama_model(server))
    assert server.chat_requests[0]["format"] == SCHEMA
    assert answer(chunks) == GOOD and isinstance(chunks[-1], Done)


async def test_ollama_invalid_output_raises_before_done():
    server = FakeOllama(loaded=["qwen2.5:1.5b"], plans=[OllamaPlan([part("blabla"), final()])])
    seen = []
    with pytest.raises(ProviderError) as exc:
        async for chunk in ollama_model(server).stream(REQUEST):
            seen.append(chunk)
    assert exc.value.code == "invalid_output" and not any(isinstance(c, Done) for c in seen)


# --- OpenAI, Groq : `response_format` json_schema ----------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "tag", "strict"),
    [("openai", "openai/gpt-6-luna", True), ("groq", "groq/openai/gpt-oss-20b", False)],
)
async def test_openai_compatible_sends_json_schema_response_format(provider, tag, strict):
    fake = FakeCloud(provider, [Plan(chat_stream([GOOD[:10], GOOD[10:]]))])
    chunks = await collect(cloud_model(provider, tag, fake))
    assert fake.bodies[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "schema": SCHEMA, "strict": strict},
    }
    assert answer(chunks) == GOOD and isinstance(chunks[-1], Done)


async def test_openai_invalid_output_raises():
    fake = FakeCloud("openai", [Plan(chat_stream(["{"]))])
    with pytest.raises(ProviderError) as exc:
        await collect(cloud_model("openai", "openai/gpt-6-luna", fake))
    assert exc.value.code == "invalid_output"


async def test_openai_without_schema_sends_no_response_format():
    fake = FakeCloud("openai", [Plan(chat_stream(["ok"]))])
    model = cloud_model("openai", "openai/gpt-6-luna", fake)
    _ = [c async for c in model.stream(ChatRequest([ChatMessage("user", "Salut")]))]
    assert "response_format" not in fake.bodies[0]


# --- Mistral : schéma JSON -------------------------------------------------------------------------


async def test_mistral_sends_json_schema_and_validates():
    fake = FakeCloud("mistral", [Plan(mistral_stream([GOOD[:9], GOOD[9:]]))])
    chunks = await collect(cloud_model("mistral", "mistral/mistral-small-latest", fake))
    response_format = fake.bodies[0]["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["schema"] == SCHEMA
    assert response_format["json_schema"]["name"] == "response"
    assert answer(chunks) == GOOD and isinstance(chunks[-1], Done)


async def test_mistral_invalid_output_raises():
    fake = FakeCloud("mistral", [Plan(mistral_stream(['{"score": 1}']))])
    with pytest.raises(ProviderError) as exc:
        await collect(cloud_model("mistral", "mistral/mistral-small-latest", fake))
    assert exc.value.code == "invalid_output"


# --- Anthropic : `output_config.format` ------------------------------------------------------------

HAIKU = "anthropic/claude-haiku-5-5"


async def test_anthropic_sends_the_native_format_without_any_forced_tool():
    before = copy.deepcopy(SCHEMA)
    fake = FakeCloud("anthropic", [Plan(anthropic_stream([GOOD[:8], GOOD[8:]]))])
    chunks = await collect(cloud_model("anthropic", HAIKU, fake))
    body = fake.bodies[0]
    assert body["output_config"] == {
        "format": {
            "type": "json_schema",
            "schema": {
                "type": "object",
                "properties": {
                    "score": {
                        "type": "integer",
                        "description": "Contraintes : minimum 0, maximum 100.",
                    },
                    "reason": {"type": "string"},
                },
                "required": ["score", "reason"],
                "additionalProperties": False,
            },
        }
    }
    assert "tool_choice" not in body and "tools" not in body
    assert before == SCHEMA  # nettoyé sur une copie
    assert answer(chunks) == GOOD
    assert chunks[-1].result.finish_reason == "stop"


async def test_anthropic_without_schema_sends_no_output_config():
    fake = FakeCloud("anthropic", [Plan(anthropic_stream(["ok"]))])
    model = cloud_model("anthropic", HAIKU, fake)
    _ = [c async for c in model.stream(ChatRequest([ChatMessage("user", "Salut")]))]
    assert "output_config" not in fake.bodies[0]


async def test_a_judge_score_out_of_bounds_is_still_refused_locally():
    fake = FakeCloud("anthropic", [Plan(anthropic_stream(['{"score": 150, "reason": "x"}']))])
    request = ChatRequest([ChatMessage("user", "Note.")], response_schema=JUDGE_SCHEMA)
    with pytest.raises(ProviderError) as exc:
        _ = [c async for c in cloud_model("anthropic", HAIKU, fake).stream(request)]
    assert exc.value.code == "invalid_output"
    assert exc.value.technical == "$.score : supérieur à 100"
    sent = fake.bodies[0]["output_config"]["format"]["schema"]["properties"]["score"]
    assert "minimum" not in sent and "maximum" not in sent


def test_anthropic_schema_moves_what_the_api_refuses_into_descriptions():
    schema = {
        "type": "object",
        "properties": {
            # Un champ peut porter le nom d'un mot-clé : il reste un champ.
            "minimum": {"type": "number", "multipleOf": 0.5, "description": "Le plancher."},
            "minLength": {"type": "string", "minLength": 2, "maxLength": 5},
            "tags": {
                "type": "array",
                "minItems": 2,
                "maxItems": 4,
                "items": {"type": "integer", "exclusiveMinimum": 0},
            },
            "one": {"type": "array", "minItems": 1, "items": {"type": "string", "maxLength": 9}},
            "choice": {"oneOf": [{"type": "null"}, {"type": "object", "properties": {}}]},
            "ref": {"$ref": "#/$defs/n"},
        },
        "additionalProperties": True,
        "$defs": {"n": {"type": ["object", "null"], "additionalProperties": {"type": "string"}}},
    }
    before = copy.deepcopy(schema)
    assert anthropic_schema(schema) == {
        "type": "object",
        "properties": {
            "minimum": {
                "type": "number",
                "description": "Le plancher. Contraintes : multipleOf 0.5.",
            },
            "minLength": {
                "type": "string",
                "description": "Contraintes : minLength 2, maxLength 5.",
            },
            "tags": {
                "type": "array",
                "items": {"type": "integer", "description": "Contraintes : exclusiveMinimum 0."},
                "description": "Contraintes : minItems 2, maxItems 4.",
            },
            "one": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string", "description": "Contraintes : maxLength 9."},
            },
            "choice": {
                "anyOf": [
                    {"type": "null"},
                    {"type": "object", "properties": {}, "additionalProperties": False},
                ]
            },
            "ref": {"$ref": "#/$defs/n"},
        },
        "additionalProperties": False,
        "$defs": {"n": {"type": ["object", "null"], "additionalProperties": False}},
    }
    assert schema == before


@pytest.mark.parametrize(
    "schema",
    [
        prompts.CLAIMS_SCHEMA,
        prompts.VERDICT_SCHEMA,  # `type` en liste : `["integer", "null"]`
        prompts.QUESTIONS_SCHEMA,
        prompts.USEFUL_SCHEMA,
        *(s.schema for s in SCENARIOS if s.schema is not None),
    ],
)
def test_the_other_schemas_of_the_app_are_sent_unchanged(schema):
    assert anthropic_schema(schema) == schema


async def test_anthropic_invalid_output_raises():
    fake = FakeCloud("anthropic", [Plan(anthropic_stream(['{"score": "x"}']))])
    with pytest.raises(ProviderError) as exc:
        await collect(cloud_model("anthropic", HAIKU, fake))
    assert exc.value.code == "invalid_output"


@pytest.mark.parametrize(
    ("stop", "code", "cause"),
    [
        ("refusal", "cloud_error", "Le modèle a refusé de répondre"),
        ("max_tokens", "cloud_error", "limite de 16000 jetons atteinte"),
        ("model_context_window_exceeded", "cloud_error", "fenêtre de contexte du modèle pleine"),
        ("schema_enforcement_failed", "invalid_output", "n'a pas pu imposer le schéma"),
    ],
)
async def test_an_abnormal_end_names_its_cause_instead_of_unreadable_json(stop, code, cause):
    fake = FakeCloud("anthropic", [Plan(anthropic_stream(['{"score": 8'], stop=stop))])
    seen = []
    with pytest.raises(ProviderError) as exc:
        async for chunk in cloud_model("anthropic", HAIKU, fake).stream(REQUEST):
            seen.append(chunk)
    assert exc.value.code == code
    assert cause in exc.value.technical and f"« {stop} »" in exc.value.technical
    assert "JSON" not in exc.value.technical
    assert not any(isinstance(c, Done) for c in seen)
    # Les clés de `detail` sont déclarées pour ce code : l'enveloppe se construit.
    envelope = build_envelope(code, exc.value.technical, **exc.value.detail)
    if code == "cloud_error":
        assert envelope["message"] == "Anthropic a refusé ou interrompu la requête."


async def test_a_refusal_without_schema_is_an_error_with_its_category():
    stream = anthropic_blocks_stream(
        [], stop="refusal", stop_details={"type": "refusal", "category": "cyber"}
    )
    fake = FakeCloud("anthropic", [Plan(stream)])
    model = cloud_model("anthropic", HAIKU, fake)
    with pytest.raises(ProviderError) as exc:
        _ = [c async for c in model.stream(ChatRequest([ChatMessage("user", "x")]))]
    assert exc.value.code == "cloud_error"
    assert exc.value.technical == (
        "Le modèle a refusé de répondre (stop_reason « refusal », catégorie « cyber »)."
    )
