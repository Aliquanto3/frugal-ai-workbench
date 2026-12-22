---
title: 'Adaptateur Anthropic : sortie structurée native et raisonnement rendu'
type: 'bugfix'
created: '2026-12-22'
status: 'review'
baseline_commit: 'de87fe11bed7c4effc08a8223d2a168e2d4ab565'  # pragma: allowlist secret
---

# Adaptateur Anthropic : sortie structurée native et raisonnement rendu

**Problème.** `response_schema` passait par un outil forcé ; Opus et Sonnet 5.5 et 5.6 refusent tout
`tool_choice` forcé (400). Le raisonnement signé n'était pas rendu dans les boucles d'outils.

## Fait

1. `response_schema` part dans `output_config.format`, pour tous les modèles Claude. `anthropic_schema`
   nettoie une copie : contraintes refusées déplacées dans `description`, `oneOf` en `anyOf`,
   `additionalProperties: false` partout. `StructuredCheck` garde le schéma d'origine.
   `anthropic.transform_schema` (SDK 1.15.0) écarté : `AssertionError` sur `["integer", "null"]`.
2. Fins anormales : `refusal` (avec ou sans schéma), et `max_tokens` ou
   `model_context_window_exceeded` avec un schéma, lèvent `cloud_error` ; `schema_enforcement_failed`
   lève `invalid_output`. La cause est dans `detail.technical`. Aucun code ajouté.
3. `ProviderTurn` (`models/port.py`) : blocs reçus, portés par `Done`, recopiés par `agents/loop.py`,
   rendus tels quels au même modèle.

## Conséquences à connaître

- Un juge Claude qui refuse ou dont la réponse est coupée donne « non évalué : juge indisponible »
  (avant : « sortie du juge invalide » pour une réponse coupée).
- Au Banc d'essai, un refus ou une coupure avec format imposé finit en erreur, pas en « format violé ».

## Non vérifié

- Aucun appel réel à l'API : tests sur le vrai SDK avec un transport simulé.

Preuves : `tests/v2/unit/test_structured_output.py`, `tests/v2/unit/test_tool_calls.py`,
`tests/v2/web/test_agent_api.py`.
