---
title: 'Les défauts agent et rag s''appuient sur le banc'
type: 'feature'
created: '2026-12-21'
status: 'draft'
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
| Égalité | A 0,77 [0,68–0,85], B 0,72 [0,64–0,80], B plus rapide ici | `agent` = B, raison « à égalité avec 1 autre, le plus rapide » | Débit inconnu pour un du groupe : plus petite empreinte |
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
- [ ] `src/frugal_ai_workbench/models/bench_results.py` -- ajouter `LoadedBench.machine_order()` (PC pro puis les autres) et `usage_scope(tag, digest, usage) -> QualityScope | None` (mêmes poids seulement, premier poste dont un résultat couvre l'usage) -- source unique du score pour 5.7 et 5.8.
- [ ] `src/frugal_ai_workbench/models/usage_references.py` -- utiliser `machine_order()` ; exposer le libellé de mesure par usage -- pas de logique dupliquée.
- [ ] `src/frugal_ai_workbench/models/defaults.py` -- `AGENT_MIN_TOOLS_SCORE`, `RAG_MIN_SCORE` ; `choose_default(..., bench=None)` et `is_eligible(..., bench=None)` selon le contrat ; `ModelDefaults(registry, preferences, bench=None)` lit `bench.current()` hors boucle ; docstring du module mise à jour -- règle du contrat.
- [ ] `src/frugal_ai_workbench/web/app.py` -- passer `app.state.registry.bench` -- branchement.
- [ ] `tests/v2/unit/test_defaults.py` (ou `test_defaults_bench.py`) -- un test par ligne de la matrice, éligibilité, raison (score, version, égalité) ; banc construit en mémoire -- preuve de la règle.
- [ ] `tests/v2/unit/test_bench_results.py` -- `usage_scope` : mêmes poids, autre version, `null`, ordre des postes.
- [ ] `tests/v2/web/test_defaults.py` -- un test de bout en bout : fichier de banc copié sous `base_dir` tmp, `GET /api/models/defaults?purpose=agent` cite la mesure ; `PUT` d'un modèle à 0 % = `422 model_not_eligible`.
- [ ] `_bmad-output/implementation-artifacts/sprint-status.yaml` -- 5-7 en `review` à la fin.

**Acceptance Criteria:**
- Given le banc v0.5.0 réel et des modèles installés de ce banc, when on demande `agent` et `rag`, then le défaut et sa raison suivent `contrat/5-7.md` (vérification manuelle par script, résultat consigné dans les notes).
- Given une préférence `agent` sur un modèle devenu inéligible, when on lit le défaut, then la règle s'applique et la préférence reste enregistrée.
- Given `python -m pytest tests/v2`, then tout passe, y compris `test_layers.py`.

## Implementation Notes

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `python -m pytest tests/v2 -q` -- expected: tout vert (e2e exclus).
- `python .claude/cost-kit/controle_rapide.py` -- expected: lint et format propres sur les fichiers modifiés.
