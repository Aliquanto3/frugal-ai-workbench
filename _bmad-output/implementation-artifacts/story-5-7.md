---
title: 'Les défauts agent et rag s''appuient sur le banc'
type: 'feature'
created: '2026-12-21'
status: 'in-review'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '4e99962b6018844151b902fed4ef9c9b55152bdd'
context:
  - '{project-root}/AGENTS.md'
  - '{project-root}/_bmad-output/specs/spec-frugal-ai-workbench-v2/contrat/5-7.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-5-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Les défauts `agent` et `rag` reposent sur un seuil de paramètres choisi à la main (3 milliards actifs), alors que slm-quality-bench publie maintenant (v0.5.0, sur `master`) un score par modèle pour l'appel d'outils (`tools`) et la réponse sur documents (`rag`). Un petit MoE bien noté (lfm2.5:8b-a1b, 74 % en `tools`) est écarté, un modèle à 0 % en `tools` (phi4-mini) est proposé.

**Approach:** Appliquer la règle de `contrat/5-7.md` : mesurés au-dessus d'un plancher de 0,6, groupe à égalité avec le meilleur, le plus rapide ; règle provisoire pour les non mesurés ; repli inchangé (`agent` vide, `rag` sur `chat`). L'éligibilité du sélecteur suit la même règle. La raison cite la mesure.

## Boundaries & Constraints

**Always:** `contrat/5-7.md` fait foi (décisions d'Anaël du 2026-12-21). Score d'un modèle = règle de la 5.8 (piste sans raisonnement, complet, campagne récente ; poste de référence puis les autres), mêmes poids seulement : « autre version », score `null` ou absent = non mesuré ; un `0` est une mesure. `tools_verified` reste exigé pour `agent`. Banc indisponible = règle provisoire pour tous. Aucun appel d'Ollama ni lecture réseau en plus ; le banc se lit par `BenchReferences.current()` hors de la boucle (`asyncio.to_thread`). `chat`, `arena`, `judge` inchangés. `verify_min_params_b` (8.1c) reste `RAG_MIN_PARAMS_B`.

**Never:** modifier `benchmarks/` ou le fichier réel ; ajouter un champ à `GET /api/models/defaults` ou à `GET /api/models` ; importer `frugal_ai_workbench.web` depuis `models/` ; changer le front ; effacer une préférence devenue inéligible (elle cesse seulement de s'appliquer).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Mesuré gagne | A mesuré `tools` 0,74 (1,5 B actifs), B non mesuré 9 B, outils vérifiés | `agent` = A, raison « … 74 % (slm-quality-bench v0.5.0) … » | — |
| Égalité | A 0,77 [0,68–0,85], B 0,72 [0,64–0,80], B plus rapide ici | `agent` = B, raison « à égalité avec 1 autre, le plus rapide » | Débit inconnu pour un du groupe : A (meilleur score), « le mieux noté (débit non mesuré sur ce poste) » |
| Sous le plancher | A mesuré 0,55 (8 B), aucun autre | `agent` : `tags: []`, raison avec les conditions ; A non éligible | Jamais repris par la règle provisoire |
| Score 0 | phi4-mini `tools` 0,0 | non éligible `agent`, jamais défaut | — |
| Non mesuré | score `null`, usage absent, autre version, absent du banc | règle provisoire, raison « non mesuré par le banc » | — |
| Banc absent | fichier manquant ou autre schéma | règle provisoire pour tous, raison « références du banc indisponibles » | Pas d'erreur de route |
| `rag` sans candidat | aucun mesuré ≥ 0,6, aucun non mesuré ≥ 3 B | défaut `chat`, raison qui le dit | — |
| Outils non vérifiés | A mesuré 0,80, `tools_verified` faux | A écarté d'`agent` | — |

</frozen-after-approval>

## Code Map

- `src/frugal_ai_workbench/models/bench_results.py` -- `LoadedBench` : `find(tag, digest)` (`version` `exact`/`other_version`), `best_result(match, machine_id, usage)`, `usage_score(result, usage)`, `machines`, `BenchMachine.is_pc_pro`, `bench_version`. Ajouter ici l'ordre des postes et le score d'un usage pour des poids installés.
- `src/frugal_ai_workbench/models/usage_references.py` -- `build_usage_references` calcule l'ordre des postes (l. 351-355), `_interval`, le plancher du groupe (l. 311-313), `USAGES` (libellés « Part de … »). Réutiliser via `bench_results.py`, pas de copie ; la sortie de `GET /api/references` ne change pas.
- `src/frugal_ai_workbench/models/defaults.py` -- `_agent`, `_rag`, `choose_default`, `is_eligible`, `ModelDefaults.get/choose` (préférence gardée si le tag est dans `cands` : la limiter aux éligibles pour `agent` et `rag`). Constantes près de `AGENT_MIN_PARAMS_B`.
- `src/frugal_ai_workbench/models/registry.py` -- `ModelRegistry.bench` (`BenchReferences`), `ModelInfo.digest` ; rien à changer.
- `src/frugal_ai_workbench/web/app.py:335` -- `ModelDefaults(app.state.registry, app.state.preferences)` : lui passer le banc du registre.
- `tests/v2/unit/test_defaults.py` -- helper `info(...)` (ajouter `digest`), 28 tests existants à garder verts.
- `tests/v2/unit/test_bench_results.py`, `tests/v2/web/test_defaults.py` -- modèles de test ; `make_settings` isole `base_dir` en tmp (le banc réel n'y est pas lu).

## Tasks & Acceptance

**Execution:**
- [x] `src/frugal_ai_workbench/models/bench_results.py` -- ajouter `LoadedBench.machine_order()` (PC pro puis les autres) et `usage_scope(tag, digest, usage) -> QualityScope | None` (mêmes poids seulement, premier poste dont un résultat couvre l'usage) -- source unique du score pour 5.7 et 5.8.
- [x] `src/frugal_ai_workbench/models/usage_references.py` -- utiliser `machine_order()` ; exposer le libellé de mesure par usage -- pas de logique dupliquée.
- [x] `src/frugal_ai_workbench/models/defaults.py` -- `AGENT_MIN_TOOLS_SCORE`, `RAG_MIN_SCORE` ; `choose_default(..., bench=None)` et `is_eligible(..., bench=None)` selon le contrat ; `ModelDefaults(registry, preferences, bench=None)` lit `bench.current()` hors boucle ; docstring du module mise à jour -- règle du contrat.
- [x] `src/frugal_ai_workbench/web/app.py` -- passer `app.state.registry.bench` -- branchement.
- [x] `tests/v2/unit/test_defaults.py` (ou `test_defaults_bench.py`) -- un test par ligne de la matrice, éligibilité, raison (score, version, égalité) ; banc construit en mémoire -- preuve de la règle.
- [x] `tests/v2/unit/test_bench_results.py` -- `usage_scope` : mêmes poids, autre version, `null`, ordre des postes.
- [x] `tests/v2/web/test_defaults.py` -- un test de bout en bout : fichier de banc copié sous `base_dir` tmp, `GET /api/models/defaults?purpose=agent` cite la mesure ; `PUT` d'un modèle à 0 % = `422 model_not_eligible`.
- [x] `_bmad-output/implementation-artifacts/sprint-status.yaml` -- 5-7 en `review` à la fin.

**Acceptance Criteria:**
- Given le banc v0.5.0 réel et des modèles installés de ce banc, when on demande `agent` et `rag`, then le défaut et sa raison suivent `contrat/5-7.md` (vérification manuelle par script, résultat consigné dans les notes).
- Given une préférence `agent` sur un modèle devenu inéligible, when on lit le défaut, then la règle s'applique et la préférence reste enregistrée.
- Given `python -m pytest tests/v2`, then tout passe, y compris `test_layers.py`.

## Implementation Notes

- Source unique du score : `LoadedBench.usage_scope(tag, digest, usage)` (mêmes poids seulement, puis `match_scope` : premier poste de `machine_order()` dont un résultat couvre l'usage). `usage_references.py` passe par `match_scope`, `reference_machine()` et `tied_with_best` (groupe des meilleurs, déplacé dans `bench_results.py`) ; il expose `MEASURES` (libellé « Part de … » par usage). Sortie de `GET /api/references` inchangée (tests 5.8 verts).
- `defaults.py` : `BENCH_RULES` (`agent` → `tools`, `rag` → `rag`, plancher, seuil provisoire), `bench_scope`, `is_eligible(info, purpose, bench=None)`, `choose_default(..., bench=None)`. Sans banc (`None`) ou banc indisponible : règle provisoire pour tous, donc les appels existants sans `bench` gardent le comportement d'avant. `ModelDefaults` lit `bench.current()` par `asyncio.to_thread`, pour `agent` et `rag` seulement ; une préférence `agent`/`rag` hors des éligibles cesse de s'appliquer sans être effacée.
- Étape 2 de `agent` : clé d'avant la 5.7 gardée telle quelle (précision globale si mesurée, puis débit, empreinte, tag).
- Égalité départagée par l'empreinte (débit inconnu pour un membre du groupe) : la raison dit « le plus léger (débit non mesuré sur ce poste) » au lieu de « le plus rapide ».
- Pourcentage : entier, espace insécable avant `%`.
- Vérification manuelle (banc réel v0.5.0, les 30 modèles du banc supposés installés avec leurs poids, outils vérifiés d'après `capabilities`, tient si `model_size_mib` ≤ 12 Go, débit non mesuré sur ce poste ; script hors dépôt) :
  - `agent` → `lfm3:1.7b-q4_K_M` : « Meilleure part d'appels d'outils corrects publiée parmi les modèles aux outils vérifiés qui tiennent en mémoire : 66 % (slm-quality-bench v0.5.0) ; à égalité avec 9 autres, le plus léger (débit non mesuré sur ce poste). » Meilleur du groupe : qwen3.5:4b (77 %) ; les intervalles larges du banc mettent 10 modèles à égalité, et sans débit mesuré l'empreinte départage.
  - `rag` → `nemotron-3-nano:4b` : « Meilleure part de réponses justes sur documents publiée parmi les modèles qui tiennent en mémoire : 63 % (slm-quality-bench v0.5.0) ; à égalité avec 5 autres, le plus léger (débit non mesuré sur ce poste). »
  - Éligibilité : `phi4-mini:3.8b` (0 % en `tools`) non éligible `agent` ; `lfm2.5:8b-a1b-q4_K_M` (74 %, 1,5 B actifs) éligible `agent`, non éligible `rag` (42 %) ; `bonsai:27b-q1_0` (`tools` non mesuré, 27 B) éligible par la règle provisoire.

## Spec Change Log

- 2026-12-21, décision d'Anaël après l'essai sur le banc réel (groupe `agent` de 10 modèles, lfm3:1.7b à 66 % retenu devant qwen3.5:4b à 77 %) : sans débit mesuré pour tout le groupe, le départage se fait au meilleur score, plus à l'empreinte. Ligne « Égalité » de la matrice et `contrat/5-7.md` amendés. KEEP : groupe à égalité, plancher, étapes 2 et 3, éligibilité inchangés.

## Review Triage Log

## Verification

**Commands:**
- `python -m pytest tests/v2 -q` -- expected: tout vert (e2e exclus).
- `python .claude/cost-kit/controle_rapide.py` -- expected: lint et format propres sur les fichiers modifiés.
