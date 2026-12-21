# Epic 5 Context: Suivre sa sobriété et administrer ses modèles

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Donner à l'utilisateur la maîtrise de son poste et de ses modèles : suivre en direct la charge de la machine et l'empreinte carbone de la session, retrouver l'historique carbone, installer, décharger et supprimer des modèles en sachant s'ils tiennent en mémoire, lire la fiche d'un modèle, et savoir quel modèle convient à quel usage d'après les résultats publiés par slm-quality-bench (`qb.results/1`). L'epic remplace les seuils choisis à la main par des mesures publiées et se termine par la préversion `2.0.0a5`. État au 2026-12-21 : toutes les stories sont livrées sauf la 5.7, débloquée depuis que le fichier réel v0.5.0 est synchronisé sur `master`.

## Stories

- Story 5.0 : Découper les fichiers partagés du front
- Story 5.1 : L'écran Sobriété montre la machine et la session en direct
- Story 5.2 : Retrouver l'historique carbone et ouvrir une nouvelle session
- Story 5.3 : Installer un modèle en sachant s'il tient en mémoire
- Story 5.4 : Décharger, supprimer un modèle et choisir ses défauts
- Story 5.5 : Récupérer le reranker depuis l'écran Modèles
- Story 5.6 : La fiche modèle explique son débit et ce qu'il donne sur d'autres postes
- Story 5.7 : Les défauts `agent` et `rag` s'appuient sur le banc
- Story 5.8 : Quel modèle pour quel usage (préversion 2.0.0a5)

## Requirements & Constraints

- Résultats du banc : lus seulement depuis `benchmarks/slm-quality/slm-quality-results.json`, jamais par le réseau ; ce fichier (écrit par `scripts/sync_slm_results.py`) n'est jamais modifié à la main. Les tests utilisent la fixture `tests/v2/fixtures/slm-quality-results.sample.json`, à compléter si un cas manque.
- Le fichier v0.5.0 publie les usages `abstention`, `extraction`, `instructions`, `rag`, `reasoning`, `tools`, `writing`, avec `score`, `ci_low`, `ci_high` par usage ; poste de référence `tour-rtx3050`.
- Un `null` n'est jamais affiché ni traité comme 0 (« inconnu » ou « non classé ») ; un score `0` publié est une vraie mesure. Fractions affichées en pourcentage ; `energy` seulement si `status = "measured"`.
- Budget de lecture : toute route `GET` sans paramètre de chemin répond en < 300 ms Ollama arrêté (test paramétré qui inclut d'office les nouvelles routes) ; aucun appel supplémentaire à Ollama pour calculer un défaut.
- Seules deux actions explicites téléchargent (installer un modèle Ollama, récupérer le reranker), chacune en run `pull`.
- Les choix de l'utilisateur (défauts, réglages) vont dans la table `preferences`, jamais dans `frugal-ai-workbench.toml`.
- Erreurs : liste fermée dans `errors.py` (codes ajoutés en fin de liste), messages en français, `detail` objet. Codes de l'epic : `pull_failed`, `model_in_use`, `model_not_eligible`, `model_delete_failed`.
- Écrans : axe-core sans violation en clair et en sombre, formats `fr-FR`, aucune couleur seule pour porter une information.

## Technical Decisions

- Jointure du banc : `results[]` se joint à `models[]` sur `(model, digest)` ; un modèle installé correspond par `(tag, digest)`, à défaut par tag avec la mention « autre version ». Modèle pydantic `extra="ignore"` ; `schema` ≠ `qb.results/1` ou fichier absent = références indisponibles avec raison.
- Score d'un modèle pour un usage (commun à 5.7 et 5.8) : piste sans raisonnement d'abord, puis résultat complet, puis campagne la plus récente, sur le poste de référence, à défaut un autre poste. Groupe des meilleurs : le meilleur score, plus ceux dont `ci_high` atteint le `ci_low` du meilleur (intervalle absent = score seul).
- Défauts calés sur le banc (5.7, décisions du 2026-12-21) : forme de `GET /api/models/defaults` inchangée ; `chat`, `arena`, `judge` inchangés. Constantes dans `models/defaults.py` : `AGENT_MIN_TOOLS_SCORE = 0.6` (usage `tools`), `RAG_MIN_SCORE = 0.6` (usage `rag`) ; `AGENT_MIN_PARAMS_B` et `RAG_MIN_PARAMS_B` (3,0) gardés pour la règle provisoire. Pour `agent` et `rag` : (1) candidats mesurés au-dessus du plancher, groupe à égalité avec le meilleur, départagé par le débit mesuré sur ce poste (sinon la plus petite empreinte), puis le tag ; (2) sinon non mesurés au-dessus du seuil de paramètres actifs (règle d'avant) ; (3) sinon `agent` = `tags: []`, `rag` = défaut `chat`. Un mesuré sous le plancher n'est jamais repris en (2). « Autre version », score `null` ou usage absent = non mesuré. Candidats : locaux de conversation qui tiennent, hors raisonnement, `tools_verified` en plus pour `agent`.
- Raison du défaut : dit quelle étape a choisi ; à l'étape 1, cite le libellé de mesure de l'usage (`models/usage_references.py`), le score en pourcentage entier, la version du banc et l'égalité éventuelle.
- Éligibilité (sélecteur et `422 model_not_eligible` du `PUT`) alignée sur la règle : mesuré = score ≥ 0,6, non mesuré = ≥ 3 milliards de paramètres actifs (outils vérifiés en plus pour `agent`) ; mémoire hors éligibilité, cloud éligible. Une préférence devenue inéligible après une synchro cesse de s'appliquer sans être effacée.
- `ModelInfo.accuracy` est renseignée depuis le banc (active la règle du juge sur la précision) ; débit mesuré = médiane du `tps` des feuilles `ok` de `runs`.
- `fits` et la mémoire nécessaire sont calculés par `hardware/` (RAM libre, VRAM NVML, modèles chargés, cache KV) ; le front ne calcule aucune mesure.

## UX & Interaction Patterns

- Front (AD-20) : Custom Elements `wl-` sans Shadow DOM, un store et un client SSE uniques ; textes dans `static/i18n/` découpés par écran (5.0), chaque écran déclare ses routes.
- Écran Modèles : un modèle qui ne tient pas reste installable via « Installer quand même » ; « Changer » ouvre `wl-model-picker` filtré sur les seuls éligibles (un inéligible n'est pas proposé plutôt que refusé) ; la raison du défaut s'affiche en aide.
- Références : cartes par usage par défaut, segments « Cartes · Tableau », libellé « Part de … » en tête, aucun rang inventé dans un groupe à égalité.

## Cross-Story Dependencies

- 5.7 s'appuie sur la lecture du banc de 5.6 (`models/bench_results.py`), sur la règle de score et de groupe de 5.8, et modifie l'éligibilité de 5.4 (dont `wl-model-picker` et le refus du `PUT`). `verify_min_params_b` (8.1c) reste égal à `RAG_MIN_PARAMS_B`.
- 5.7 réécrit la décision Q7 : le banc publie désormais l'usage `rag`, le repli `rag` → `chat` ne vaut plus que faute de candidat (étape 3).
- Le défaut `agent` sert l'écran Agent seul (Epic 6) et le défaut `rag` l'écran Discussion (Epic 4) : leur comportement doit rester cohérent avec la nouvelle raison affichée.
