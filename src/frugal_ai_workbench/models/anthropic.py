"""Adaptateur du port `ChatModel` pour Anthropic (Claude), sur le SDK officiel (AD-8).

Copie adaptée du streaming de `src/core/providers/anthropic_provider.py` (v1), sans
`get_langchain_model` et sans importer la v1 ; la lecture des événements bruts
(`message_start`, `content_block_delta`, `message_delta`) suit celle du harnais
`harness_lab/models/anthropic_messages.py`. Le SDK n'est importé que dans la fonction (AD-4).

`temperature` n'est pas envoyée : les modèles Claude actuels refusent les paramètres
d'échantillonnage (erreur 400). Les messages `system` vont dans le champ `system`. L'adaptateur émet
des `TextDelta` (`thinking_delta` sur le canal `thought`), les `ToolCall` des blocs `tool_use`
(story 6.1, `models/tool_format.py`), puis un seul `Done` avec
`tps_source = "wallclock"`. `response_schema` part dans `output_config.format` (sortie structurée
native), jamais par un outil forcé : Claude 5.5 et 5.6 refusent tout `tool_choice` forcé (400). Un
refus ou une réponse structurée coupée lève `ProviderError` avec sa cause. Le `Done` d'un tour qui
appelle des outils porte les blocs reçus (`ProviderTurn`), à rendre avec les résultats. Il ne calcule
pas de CO2, n'écrit pas en base et ne lit pas `allow_cloud`. Flux et client sont fermés dans un
`finally` (annulation comprise).
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from frugal_ai_workbench.errors import ProviderError
from frugal_ai_workbench.models.cloud import (
    CONNECT_TIMEOUT_S,
    PROVIDER_NAMES,
    HttpClientFactory,
    WallClock,
    close_quietly,
    key_missing,
    model_of,
    translate_error,
)
from frugal_ai_workbench.models.port import (
    ChatChunk,
    ChatRequest,
    Done,
    ModelRef,
    ProviderTurn,
    TextDelta,
    ToolCall,
)
from frugal_ai_workbench.models.structured import StructuredCheck
from frugal_ai_workbench.models.tool_format import (
    anthropic_messages,
    anthropic_tools,
    new_call_id,
    parse_arguments,
)

DEFAULT_MAX_TOKENS = 16_000  # `max_tokens` est obligatoire chez Anthropic ; le raisonnement en use


# Contraintes retirées du schéma envoyé à `output_config.format`, qui les refuse (400) ; `minItems` :
# au-delà de 1 seulement. `minLength` et `maxLength` sont acceptés mais non appliqués par l'API :
# retirés par prudence (`StructuredCheck` ne les vérifie pas non plus).
_REFUSED_KEYS = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
}


def anthropic_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Copie de `schema` acceptée par `output_config.format` : les contraintes retirées passent dans
    `description` (le modèle les lit ; `StructuredCheck` les vérifie, sauf les longueurs), `oneOf` devient `anyOf` et tout
    objet reçoit `additionalProperties: false`. `anthropic.transform_schema` ne convient pas : il
    échoue sur un `type` en liste (`["integer", "null"]`, juge RAG)."""
    clean: dict[str, Any] = {}
    moved: list[str] = []
    for key, value in schema.items():
        if key in _REFUSED_KEYS or (key == "minItems" and value > 1):
            moved.append(f"{key} {json.dumps(value)}")
        elif key in ("properties", "$defs", "definitions"):
            clean[key] = {name: anthropic_schema(node) for name, node in value.items()}
        elif key in ("anyOf", "oneOf", "allOf"):
            nodes = [anthropic_schema(node) for node in value]
            clean["anyOf" if key == "oneOf" else key] = nodes
        elif key == "items" and isinstance(value, dict):
            clean[key] = anthropic_schema(value)
        else:
            clean[key] = value
    if moved:
        notes = f"Contraintes : {', '.join(moved)}."
        clean["description"] = f"{clean.get('description', '')} {notes}".strip()
    kind = clean.get("type")
    if "properties" in clean or kind == "object" or (isinstance(kind, list) and "object" in kind):
        clean["additionalProperties"] = False
    return clean


def _stop_error(
    reason: str | None, category: str | None, max_tokens: int, structured: bool
) -> ProviderError | None:
    """Fin anormale qui ne doit pas passer pour une réponse : un refus, toujours ; une réponse coupée
    ou un schéma non tenu, seulement si une sortie structurée est demandée (un texte coupé reste
    lisible, `finish_reason = "length"`)."""
    code = "cloud_error"
    if reason == "refusal":
        about = f", catégorie « {category} »" if category else ""
        cause = f"Le modèle a refusé de répondre (stop_reason « refusal »{about})."
    elif not structured:
        return None
    elif reason == "max_tokens":
        cause = (
            f"Réponse structurée coupée : limite de {max_tokens} jetons atteinte "
            "(stop_reason « max_tokens »)."
        )
    elif reason == "model_context_window_exceeded":
        cause = (
            "Réponse structurée coupée : fenêtre de contexte du modèle pleine "
            "(stop_reason « model_context_window_exceeded »)."
        )
    elif reason == "schema_enforcement_failed":
        code = "invalid_output"
        cause = (
            "Le fournisseur n'a pas pu imposer le schéma demandé "
            "(stop_reason « schema_enforcement_failed »)."
        )
    else:
        return None
    keys = {"provider": "anthropic", "provider_name": PROVIDER_NAMES["anthropic"]}
    return ProviderError(code, cause, **(keys if code == "cloud_error" else {}))


def _returnable(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocs reçus, tels quels et dans l'ordre, moins ceux que l'API refuse en entrée (400) : un texte
    vide ou blanc, et un raisonnement en fin de message (tour coupé, souvent sans signature). Un bloc
    de raisonnement au texte vide est gardé : sa signature porte le raisonnement."""
    kept = [b for b in blocks if b.get("type") != "text" or (b.get("text") or "").strip()]
    while kept and kept[-1].get("type") in ("thinking", "redacted_thinking"):
        kept.pop()
    return kept


def _field(obj: Any, name: str) -> Any:
    return getattr(obj, name, None)


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class AnthropicChatModel:
    """`ChatModel` pour un modèle Claude (`anthropic/<modèle>`)."""

    def __init__(
        self,
        ref: ModelRef,
        api_key: str | None,
        *,
        http_client: HttpClientFactory | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.ref = ref
        self._api_key = api_key
        self._http_client = http_client
        self._clock = clock

    async def stream(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        if not self._api_key:
            raise key_missing("anthropic")
        from anthropic import AsyncAnthropic, Timeout  # import paresseux (AD-4)

        clock = WallClock(self._clock)
        client_args: dict[str, Any] = {
            "api_key": self._api_key,
            "max_retries": 0,
            "timeout": Timeout(None, connect=CONNECT_TIMEOUT_S),
        }
        if self._http_client is not None:
            client_args["http_client"] = self._http_client()
        client = AsyncAnthropic(**client_args)
        system, messages = anthropic_messages(request.messages, self.ref.tag)
        extra: dict[str, Any] = {"system": system} if system else {}
        tools = anthropic_tools(request.tools)
        if tools:
            extra["tools"] = tools
        if request.response_schema is not None:
            schema = anthropic_schema(request.response_schema)
            extra["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
        max_tokens = request.max_tokens or DEFAULT_MAX_TOKENS
        structured = StructuredCheck(request.response_schema)
        # Blocs du tour par indice, dans l'ordre reçu ; entrée JSON d'un `tool_use` assemblée à part.
        blocks: dict[int, dict[str, Any]] = {}
        inputs: dict[int, str] = {}
        upstream: Any = None
        fragments = 0
        finish: str | None = None
        refusal: str | None = None
        input_tokens: int | None = None
        output_tokens: int | None = None
        try:
            upstream = await client.messages.create(
                model=model_of(self.ref.tag),
                max_tokens=max_tokens,
                messages=messages,  # type: ignore[arg-type]
                stream=True,
                **extra,
            )
            async for event in upstream:
                kind = _field(event, "type")
                if kind == "message_start":
                    usage = _field(_field(event, "message"), "usage")
                    input_tokens = _count(_field(usage, "input_tokens")) or input_tokens
                elif kind == "content_block_start":
                    index = int(_field(event, "index") or 0)
                    blocks[index] = event.content_block.to_dict()  # champs reçus, sans défauts
                    if blocks[index].get("type") == "tool_use":
                        inputs[index] = ""
                elif kind == "content_block_delta":
                    index = int(_field(event, "index") or 0)
                    block = blocks.get(index, {})
                    delta = _field(event, "delta")
                    delta_type = _field(delta, "type")
                    if delta_type == "text_delta" and _field(delta, "text"):
                        text = str(_field(delta, "text"))
                        clock.note(text)
                        fragments += 1
                        block["text"] = block.get("text", "") + text
                        structured.add(text)
                        yield TextDelta(text, "answer")
                    elif delta_type == "thinking_delta" and _field(delta, "thinking"):
                        text = str(_field(delta, "thinking"))
                        clock.note(text)
                        fragments += 1
                        block["thinking"] = block.get("thinking", "") + text
                        yield TextDelta(text, "thought")
                    elif delta_type == "signature_delta":
                        block["signature"] = _field(delta, "signature")
                    elif delta_type == "input_json_delta" and _field(delta, "partial_json"):
                        text = str(_field(delta, "partial_json"))
                        clock.note(text)
                        fragments += 1
                        if index in inputs:
                            inputs[index] += text
                elif kind == "message_delta":
                    delta = _field(event, "delta")
                    finish = _field(delta, "stop_reason") or finish
                    refusal = _field(_field(delta, "stop_details"), "category") or refusal
                    usage = _field(event, "usage")
                    output_tokens = _count(_field(usage, "output_tokens")) or output_tokens
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            mapped = translate_error("anthropic", exc, self._api_key, fragments=fragments)
            if mapped is exc:
                raise
            raise mapped from exc
        finally:
            await close_quietly(upstream)
            await close_quietly(client)
        failure = _stop_error(finish, refusal, max_tokens, request.response_schema is not None)
        if failure is not None:
            raise failure
        if not inputs:  # un tour qui appelle des outils n'est pas encore la réponse structurée
            structured.done()
        for index, received in inputs.items():
            block = blocks[index]
            arguments, error = parse_arguments(received)
            block["input"] = copy.deepcopy(arguments)  # un outil peut modifier les siens
            block["id"] = block.get("id") or new_call_id()
            yield ToolCall(block["id"], block.get("name") or "", arguments, error)
        yield Done(
            clock.result(
                finish_reason=finish, input_tokens=input_tokens, output_tokens=output_tokens
            ),
            ProviderTurn(self.ref.tag, _returnable(list(blocks.values()))) if inputs else None,
        )
