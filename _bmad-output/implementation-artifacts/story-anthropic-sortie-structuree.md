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

## Revue

### Passe 1 (2026-12-22, SHA revu db0e54b, CI absente)

Branche locale, non poussée. Règles de l'API lues dans la documentation publique d'Anthropic.

- **Important**, medium, revue, corrigé : un bloc `text` vide ou blanc reçu avant un appel d'outil
  était rendu tel quel, alors que l'API refuse ces textes en entrée (400, connu d'usage, non écrit dans
  la documentation lue) ; avant la story, il n'était pas renvoyé. `_returnable` l'écarte.
- **Important**, low, revue, corrigé : un tour coupé (`max_tokens`) dans un raisonnement placé après un
  appel d'outil rendait un bloc sans signature, en fin de message (400). `_returnable` l'écarte ; tout
  autre bloc est rendu à l'identique, raisonnement au texte vide compris.
- **Nit**, low, revue, corrigé : aucun test ne passait une réponse coupée par le juge ou le Banc
  d'essai. Deux tests ajoutés, avec un JSON lisible et conforme mais coupé : ni note, ni verdict.
- **Nit**, low, second avis 1, rejeté : `additionalProperties: {schéma}` devient `false`. L'API n'admet
  que `false` ; aucun schéma du dépôt n'est concerné.
- **Nit**, low, second avis 2, rejeté : `prefixItems`, `if/then/else` et `not` non nettoyés. Aucun
  schéma du dépôt ne les emploie ; `not` donnerait un 400 explicite, pas une fausse réponse.
- **Nit**, low, second avis 3, rejeté : texte partiel émis avant l'erreur. Conforme à la spec ; le run
  finit en erreur, et ni le juge ni le Banc ne lisent ce texte.
- **Pre-existing**, low, revue, reporté : sans schéma, un appel d'outil coupé (`max_tokens`) avant le
  premier fragment de son entrée est exécuté avec des arguments vides. Anthropic conseille de n'exécuter
  un outil que si `stop_reason` vaut `tool_use`.

Vérifié sans défaut : `citations: null` et `caller` (admis en entrée par les types du SDK 1.15.0),
estimations de jetons dans `redacted_thinking`, entrée d'outil illisible (`input: {}` et erreur rendue à
l'agent), changement de modèle, `["integer", "null"]` (forme admise ; `VERDICT_SCHEMA` n'a pas de
bornes), signature absente de la base, du flux et du `repr`. Les tours d'agent ne sont pas repris depuis
la base. Complexité : 0 constat.

À vérifier avec une clé : une boucle d'outils sur Opus 5.6 ou Sonnet 5.6 avec raisonnement, dont un
tour où un texte vide précède un autre raisonnement, et une notation RAG.

## Complément du 2026-12-22 : longueurs et modèles 5.6

- `anthropic_schema()` retire aussi `minLength` et `maxLength` (acceptés par l'API, non appliqués).
- `claude-opus-5-6` et `claude-sonnet-5-6` ajoutés : listes, prix, rang de juge derrière les 5.5.
- Repli : CO2 « non mesurable » (absents d'ecologits 0.11.3). La v1, en correctifs seulement, n'est pas touchée.
- Report : la validation locale (`StructuredCheck`) ne vérifie pas `minLength` ni `maxLength`.
