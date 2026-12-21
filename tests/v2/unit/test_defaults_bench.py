"""Défauts `agent` et `rag` calés sur le banc (story 5.7, `contrat/5-7.md`) : un test par cas de la
matrice, éligibilité, raison (score, version, égalité), préférence devenue inéligible. Le banc est
construit en mémoire ; aucun fichier de `benchmarks/` n'est lu."""

from __future__ import annotations

from typing import Any

import pytest

from frugal_ai_workbench.errors import AppError
from frugal_ai_workbench.models.bench_results import LoadedBench, ResultsFile
from frugal_ai_workbench.models.defaults import (
    AGENT_MIN_TOOLS_SCORE,
    RAG_MIN_SCORE,
    ModelDefaults,
    choose_default,
    is_eligible,
)
from frugal_ai_workbench.models.registry import ModelInfo, ModelList
from frugal_ai_workbench.store.preferences import InMemoryPreferenceStore

NBSP = "\u00a0"
Score = float | None | tuple[float, float | None, float | None]


def info(
    tag: str,
    *,
    params: float | None = 3.0,
    needed: float | None = 2.0,
    fits: bool | None = True,
    tps: float | None = None,
    tools: bool = True,
    digest: str | None = None,
    origin: str = "local",
) -> ModelInfo:
    return ModelInfo(
        tag=tag,
        name=tag if origin == "local" else tag.split("/", 1)[1],
        provider="ollama" if origin == "local" else tag.split("/")[0],
        origin=origin,
        kind="chat",
        available=True,
        digest=(digest or f"d-{tag}") if origin == "local" else None,
        size_gb=needed,
        needed_gb=needed,
        fits=fits,
        params_total_b=params,
        params_active_b=params,
        throughput_tps=tps,
        tools_verified=tools,
        co2_method="codecarbon" if origin == "local" else "unmeasurable",
    )


def bench(scores: dict[str, dict[str, Score]], version: str | None = "0.5.0") -> LoadedBench:
    """Un banc d'un poste : par tag, les scores publiés par usage (`score` ou
    `(score, ci_low, ci_high)`) ; empreinte `d-<tag>`."""
    results: list[dict[str, Any]] = []
    for tag, usages in scores.items():
        published = {}
        for usage, value in usages.items():
            score, low, high = value if isinstance(value, tuple) else (value, None, None)
            published[usage] = {"score": score, "ci_low": low, "ci_high": high}
        results.append(
            {
                "model": tag,
                "digest": f"d-{tag}",
                "machine": "tour",
                "campaign": "c1",
                "track": "think_off",
                "complete": True,
                "quality": {"usages": published},
            }
        )
    data = {
        "schema": "qb.results/1",
        "bench_version": version,
        "campaigns": [{"id": "c1", "last_line_at": "2026-12-01T10:00:00Z"}],
        "machines": [{"id": "tour", "label": "Tour", "gpu": "RTX 3050", "ram_mib": 32768}],
        "models": [{"tag": tag, "digest": f"d-{tag}"} for tag in scores],
        "results": results,
    }
    return LoadedBench(ResultsFile.model_validate(data))


UNAVAILABLE = LoadedBench(None, "missing")


def pick(models, purpose, loaded):
    return choose_default(models, purpose, bench=loaded)


# -- matrice -------------------------------------------------------------------------------------


def test_a_measured_model_above_the_floor_beats_a_bigger_unmeasured_one():
    moe = info("lfm2.5:8b-a1b", params=1.5)
    big = info("big:9b", params=9.0, needed=7.0)
    loaded = bench({"lfm2.5:8b-a1b": {"tools": 0.74}})
    result = pick([big, moe], "agent", loaded)
    assert result.tags == ["lfm2.5:8b-a1b"]
    assert f"74{NBSP}% (slm-quality-bench v0.5.0)" in result.reason
    assert "part d'appels d'outils corrects" in result.reason
    assert "égalité" not in result.reason


def test_a_tied_group_is_broken_by_the_measured_speed():
    a = info("a:8b", params=8.0, tps=20.0)
    b = info("b:4b", params=4.0, tps=40.0)
    c = info("c:4b", params=4.0, tps=90.0)  # le plus rapide, mais hors du groupe
    loaded = bench(
        {
            "a:8b": {"tools": (0.77, 0.68, 0.85)},
            "b:4b": {"tools": (0.72, 0.64, 0.80)},
            "c:4b": {"tools": (0.65, 0.60, 0.67)},
        }
    )
    result = pick([a, b, c], "agent", loaded)
    assert result.tags == ["b:4b"]
    assert f"72{NBSP}%" in result.reason
    assert "à égalité avec 1 autre, le plus rapide" in result.reason


def test_a_tied_group_without_speed_for_all_takes_the_best_score():
    a = info("a:8b", params=8.0, needed=5.0, tps=20.0)
    b = info("b:4b", params=4.0, needed=3.0)  # débit inconnu ici
    c = info("c:4b", params=4.0, needed=4.0, tps=99.0)
    loaded = bench(
        {
            "a:8b": {"tools": (0.77, 0.68, 0.85)},
            "b:4b": {"tools": (0.72, 0.64, 0.80)},
            "c:4b": {"tools": (0.70, 0.60, 0.70)},
        }
    )
    result = pick([a, b, c], "agent", loaded)
    assert result.tags == ["a:8b"]  # pas le plus léger : le score départage sans débit mesuré
    assert f"77{NBSP}%" in result.reason
    assert "à égalité avec 2 autres, le mieux noté (débit non mesuré sur ce poste)" in result.reason


def test_without_speed_equal_scores_fall_back_to_the_smallest_footprint():
    a = info("a:8b", params=8.0, needed=5.0)
    b = info("b:4b", params=4.0, needed=3.0)
    loaded = bench({"a:8b": {"tools": (0.72, 0.64, 0.80)}, "b:4b": {"tools": (0.72, 0.64, 0.80)}})
    assert pick([a, b], "agent", loaded).tags == ["b:4b"]


def test_a_measured_model_below_the_floor_is_never_taken_by_the_provisional_rule():
    low = info("low:8b", params=8.0)
    loaded = bench({"low:8b": {"tools": 0.55, "rag": 0.55}})
    agent = pick([low], "agent", loaded)
    assert agent.tags == [] and "aucun défaut" in agent.reason
    assert f"60{NBSP}%" in agent.reason and "outils vérifiés" in agent.reason
    assert not is_eligible(low, "agent", loaded) and not is_eligible(low, "rag", loaded)
    # Un non mesuré assez gros passe avant lui, par la règle provisoire.
    other = info("other:4b", params=4.0)
    assert pick([low, other], "agent", loaded).tags == ["other:4b"]


def test_a_published_zero_is_a_measure_never_a_default():
    phi = info("phi4-mini:3.8b", params=3.8)
    loaded = bench({"phi4-mini:3.8b": {"tools": 0.0}})
    assert not is_eligible(phi, "agent", loaded)
    assert pick([phi], "agent", loaded).tags == []
    assert is_eligible(phi, "agent", None)  # sans banc : règle provisoire


@pytest.mark.parametrize(
    ("scores", "model"),
    [
        ({"m:4b": {"tools": None}}, info("m:4b", params=4.0)),  # score `null`
        ({"m:4b": {"rag": 0.9}}, info("m:4b", params=4.0)),  # usage absent
        ({"m:4b": {"tools": 0.9}}, info("m:4b", params=4.0, digest="d-autres-poids")),
        ({"x:9b": {"tools": 0.9}}, info("m:4b", params=4.0)),  # absent du banc
    ],
    ids=["null", "usage-absent", "autre-version", "absent-du-banc"],
)
def test_an_unmeasured_model_follows_the_provisional_rule(scores, model):
    loaded = bench(scores)
    result = pick([model, info("tiny:1b", params=1.0)], "agent", loaded)
    assert result.tags == ["m:4b"]
    assert "non mesuré par le banc" in result.reason and "règle provisoire" in result.reason
    assert "slm-quality-bench v0.5.0" in result.reason
    assert is_eligible(model, "agent", loaded)
    assert not is_eligible(info("tiny:1b", params=1.0), "agent", loaded)


@pytest.mark.parametrize("loaded", [UNAVAILABLE, None], ids=["fichier-absent", "sans-banc"])
def test_without_the_bench_the_provisional_rule_applies_to_all(loaded):
    moe = info("lfm2.5:8b-a1b", params=1.5)
    big = info("big:9b", params=9.0)
    agent = pick([moe, big], "agent", loaded)
    assert agent.tags == ["big:9b"]
    assert agent.reason.startswith("Références du banc indisponibles")
    rag = pick([moe, big], "rag", loaded)
    assert rag.tags == ["big:9b"] and "Références du banc indisponibles" in rag.reason
    assert not is_eligible(moe, "agent", loaded) and is_eligible(big, "rag", loaded)
    none = pick([moe], "agent", loaded)
    assert none.tags == [] and "références du banc indisponibles" in none.reason


def test_rag_without_candidate_falls_back_to_the_chat_default():
    small = info("small:1b", params=1.0, needed=1.0)
    weak = info("weak:4b", params=4.0, needed=3.0)
    loaded = bench({"weak:4b": {"rag": 0.5}})
    result = pick([weak, small], "rag", loaded)
    assert result.tags == ["small:1b"]  # le défaut de `chat`
    assert "modèle de conversation par défaut" in result.reason
    assert f"60{NBSP}% en part de réponses justes sur documents" in result.reason
    assert "milliards" in result.reason


def test_rag_measured_above_the_floor_cites_its_measure():
    qwen = info("qwen3.5:4b", params=4.0, needed=3.0)
    big = info("big:9b", params=9.0, needed=7.0)
    result = pick([big, qwen], "rag", bench({"qwen3.5:4b": {"rag": 0.65}}))
    assert result.tags == ["qwen3.5:4b"]
    assert result.reason.startswith("Meilleure part de réponses justes sur documents publiée")
    assert f"65{NBSP}% (slm-quality-bench v0.5.0)" in result.reason


def test_unverified_tools_exclude_a_well_rated_model_from_agent():
    good = info("good:8b", params=8.0, tools=False)
    plain = info("plain:4b", params=4.0)
    loaded = bench({"good:8b": {"tools": 0.80}})
    assert pick([good, plain], "agent", loaded).tags == ["plain:4b"]
    assert pick([good], "agent", loaded).tags == []
    assert not is_eligible(good, "agent", loaded)


def test_measured_candidates_must_fit_in_memory_and_not_be_reasoning_models():
    no_fit = info("huge:30b", params=30.0, fits=False)
    thinking = info("qwen3-thinking:4b", params=4.0)
    loaded = bench({"huge:30b": {"tools": 0.9}, "qwen3-thinking:4b": {"tools": 0.9}})
    assert pick([no_fit, thinking], "agent", loaded).tags == []
    # L'éligibilité ignore mémoire et raisonnement.
    assert is_eligible(no_fit, "agent", loaded) and is_eligible(thinking, "agent", loaded)


def test_the_reason_names_the_bench_without_a_version_when_none_is_published():
    moe = info("lfm2.5:8b-a1b", params=1.5)
    result = pick([moe], "agent", bench({"lfm2.5:8b-a1b": {"tools": 0.74}}, version=None))
    assert f"74{NBSP}% (slm-quality-bench)." in result.reason


def test_eligibility_follows_the_rule():
    loaded = bench({"lfm2.5:8b-a1b": {"tools": 0.74, "rag": 0.4}, "phi:4b": {"tools": 0.0}})
    moe = info("lfm2.5:8b-a1b", params=1.5)
    assert is_eligible(moe, "agent", loaded)  # petit MoE bien noté
    assert not is_eligible(moe, "rag", loaded)  # mesuré sous le plancher
    assert not is_eligible(info("phi:4b", params=4.0), "agent", loaded)
    assert is_eligible(info("phi:4b", params=4.0), "rag", loaded)  # non mesuré en `rag`, 4 B
    cloud = info("anthropic/claude-opus-5-5", origin="cloud", params=None, fits=None)
    assert is_eligible(cloud, "agent", loaded) and is_eligible(cloud, "rag", loaded)
    assert is_eligible(moe, "chat", loaded)  # les autres usages ne changent pas
    assert AGENT_MIN_TOOLS_SCORE == 0.6 and RAG_MIN_SCORE == 0.6


@pytest.mark.parametrize("purpose", ["chat", "arena", "judge"])
def test_other_purposes_ignore_the_bench(purpose):
    models = [
        info("lfm2.5:8b-a1b", params=1.5, needed=5.0),
        info("big:9b", params=9.0, needed=7.0),
        info("mid:4b", params=4.0, needed=3.0),
    ]
    loaded = bench({"lfm2.5:8b-a1b": {"tools": 0.74, "rag": 0.9}})
    assert pick(models, purpose, loaded) == pick(models, purpose, None)


# -- service : préférences et banc ---------------------------------------------------------------


class FakeRegistry:
    def __init__(self, models):
        self.models = models

    async def list_models(self, *, allow_cloud: bool = False) -> ModelList:
        shown = [m for m in self.models if allow_cloud or m.origin == "local"]
        return ModelList(models=shown, ollama_up=True, refreshed_at="2026-12-21T12:00:00.000Z")


class FakeBench:
    """`BenchReferences` dont on remplace l'instantané (une synchro du banc)."""

    def __init__(self, loaded: LoadedBench) -> None:
        self.loaded = loaded

    def current(self) -> LoadedBench:
        return self.loaded


async def test_a_preference_that_became_ineligible_stops_applying_but_is_kept():
    phi = info("phi4-mini:3.8b", params=3.8)
    mid = info("mid:4b", params=4.0)
    prefs = InMemoryPreferenceStore()
    refs = FakeBench(UNAVAILABLE)
    service = ModelDefaults(FakeRegistry([phi, mid]), prefs, refs)  # type: ignore[arg-type]
    chosen = await service.choose("agent", ["phi4-mini:3.8b"])
    assert chosen.source == "preference" and chosen.tags == ["phi4-mini:3.8b"]

    refs.loaded = bench({"phi4-mini:3.8b": {"tools": 0.0}, "mid:4b": {"tools": 0.7}})  # synchro
    after = await service.get("agent")
    assert after.source == "rule" and after.tags == ["mid:4b"]
    assert after.eligible == ["mid:4b"]
    assert after.reason.startswith(
        "Votre choix « phi4-mini:3.8b » n'est plus éligible d'après le banc : la règle s'applique. "
        "Meilleure part d'appels d'outils corrects"
    )
    assert prefs.get("default_model.agent") == {"tags": ["phi4-mini:3.8b"]}  # pas effacée

    refs.loaded = UNAVAILABLE  # redevenu éligible : le choix revient
    assert (await service.get("agent")).tags == ["phi4-mini:3.8b"]


async def test_choosing_a_model_measured_at_zero_is_refused():
    phi = info("phi4-mini:3.8b", params=3.8)
    prefs = InMemoryPreferenceStore()
    refs = FakeBench(bench({"phi4-mini:3.8b": {"tools": 0.0}}))
    service = ModelDefaults(FakeRegistry([phi]), prefs, refs)  # type: ignore[arg-type]
    with pytest.raises(AppError) as err:
        await service.choose("agent", ["phi4-mini:3.8b"])
    assert err.value.code == "model_not_eligible"
    assert prefs.get("default_model.agent") is None


async def test_the_service_reads_the_bench_for_agent_and_rag_only():
    calls = []

    class Counting(FakeBench):
        def current(self) -> LoadedBench:
            calls.append(1)
            return super().current()

    moe = info("lfm2.5:8b-a1b", params=1.5)
    qwen = info("qwen3.5:4b", params=4.0, needed=3.0)
    service = ModelDefaults(
        FakeRegistry([moe, qwen, info("big:9b", params=9.0, needed=7.0)]),
        InMemoryPreferenceStore(),
        Counting(
            bench({"lfm2.5:8b-a1b": {"tools": 0.74}, "qwen3.5:4b": {"rag": 0.65}})
        ),  # type: ignore[arg-type]
    )
    for purpose in ("chat", "arena", "judge"):
        await service.get(purpose)
    assert calls == []
    agent = await service.get("agent")
    assert agent.tags == ["lfm2.5:8b-a1b"] and "lfm2.5:8b-a1b" in agent.eligible
    assert calls == [1]
    rag = await service.get("rag")
    assert rag.tags == ["qwen3.5:4b"] and rag.source == "rule"
    assert "part de réponses justes sur documents" in rag.reason
    assert f"65{NBSP}% (slm-quality-bench v0.5.0)" in rag.reason
    assert calls == [1, 1]


async def test_a_model_measured_under_the_rag_floor_is_not_eligible_nor_choosable():
    weak = info("weak:8b", params=8.0)
    prefs = InMemoryPreferenceStore()
    refs = FakeBench(bench({"weak:8b": {"rag": 0.5}}))
    service = ModelDefaults(
        FakeRegistry([weak, info("big:9b", params=9.0)]), prefs, refs  # type: ignore[arg-type]
    )
    current = await service.get("rag")
    assert "weak:8b" not in current.eligible and current.eligible == ["big:9b"]
    with pytest.raises(AppError) as err:
        await service.choose("rag", ["weak:8b"])
    assert err.value.code == "model_not_eligible" and err.value.detail["purpose"] == "rag"
    assert prefs.get("default_model.rag") is None


def test_the_provisional_reason_speaks_of_the_candidates_actually_considered():
    no_fit = info("huge:30b", params=30.0, fits=False)  # mesuré au-dessus du plancher, mais écarté
    other = info("other:4b", params=4.0)
    result = pick([no_fit, other], "agent", bench({"huge:30b": {"tools": 0.9}}))
    assert result.tags == ["other:4b"]
    assert (
        f"aucun modèle mesuré aux outils vérifiés qui tient en mémoire, hors raisonnement, "
        f"n'atteignant 60{NBSP}%"
    ) in result.reason
    rag = pick([no_fit, other], "rag", bench({"huge:30b": {"rag": 0.9}}))
    assert rag.tags == ["other:4b"]
    assert "aucun modèle mesuré qui tient en mémoire, hors raisonnement" in rag.reason


def test_inconsistent_bounds_never_empty_the_group():
    a = info("a:4b", params=4.0)
    b = info("b:4b", params=4.0)
    # Bornes inversées pour le meilleur : il reste dans son propre groupe.
    loaded = bench({"a:4b": {"tools": (0.8, 0.85, 0.82)}, "b:4b": {"tools": (0.7, 0.6, 0.75)}})
    result = pick([a, b], "agent", loaded)
    assert result.tags == ["a:4b"]
