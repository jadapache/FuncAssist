"""Run events and rubric boundaries: defaults, the expiry of finished runs and the coverage limits."""

from __future__ import annotations

import pytest

from app.schemas.agent_events import RunStepStatus
from app.schemas.artifacts.functional_improvement import FunctionalImprovementArtifact, GherkinScenario
from app.schemas.artifacts.functional_inventory import FunctionalInventoryArtifact, InventoryComponent, InventoryModule
from app.services import event_serializer
from app.services.event_serializer import AgentRunEmitter, RunRegistry
from app.services.rubric_evaluator import RubricEvaluator


def test_an_interaction_is_required_unless_said_otherwise():
  emitter = AgentRunEmitter("r1", "c1")
  event = emitter.interaction_required("i1", "Continue?", [{"label": "Yes", "value": "y"}])
  assert event.data.required is True
  assert emitter.interaction_required("i2", "Continue?", [], required=False).data.required is False


@pytest.mark.parametrize(
  "method, status",
  [("step_started", RunStepStatus.IN_PROGRESS), ("step_completed", RunStepStatus.COMPLETED), ("step_failed", RunStepStatus.FAILED)],
)
def test_each_step_event_carries_its_status_and_details(method, status):
  event = getattr(AgentRunEmitter("r1", "c1"), method)("s1", "Step", "why")
  assert (event.data.step_id, event.data.label, event.data.status, event.data.details) == ("s1", "Step", status, "why")


def finished(registry, clock, run_id, conversation_id):
  emitter = AgentRunEmitter(run_id, conversation_id)
  registry.register(emitter)
  registry.unregister(run_id)


def test_a_finished_run_is_forgotten_only_after_a_minute(monkeypatch):
  registry = RunRegistry()
  now = [1000.0]
  monkeypatch.setattr(event_serializer.time, "time", lambda: now[0])
  finished(registry, now, "old", "conv-old")
  now[0] = 1061.0
  finished(registry, now, "next", "")
  assert "old" not in registry._recently_terminated and "conv-old" not in registry._recently_terminated
  assert registry.cancel_run("next") is True


def test_a_run_finished_exactly_a_minute_ago_is_still_remembered(monkeypatch):
  registry = RunRegistry()
  now = [1000.0]
  monkeypatch.setattr(event_serializer.time, "time", lambda: now[0])
  finished(registry, now, "edge", "")
  now[0] = 1060.0
  finished(registry, now, "next", "")
  assert "edge" in registry._recently_terminated


def component(name="Login", description="Form"):
  return InventoryComponent(component_id="c", name=name, description=description)


def inventory(**over):
  base = dict(
    artifact_id="inv", title="Inventario", project_name="Atlas",
    modules=[InventoryModule(module_id="m", name="Auth", description="d", components=[component()])],
    overall_coverage=0.5, identified_risks=["risk"],
  )
  return FunctionalInventoryArtifact(**{**base, **over})


def improvement(**over):
  scenario = GherkinScenario(title="ok", given=["g"], when=["w"], then=["t"])
  base = dict(
    artifact_id="imp", title="Mejora", problem_statement="p" * 20, business_objective="o" * 15,
    actors=["a"], main_flow=["1", "2", "3"], alternate_flows=["alt"], acceptance_criteria=[scenario],
  )
  return FunctionalImprovementArtifact(**{**base, **over})


def failing(result):
  return [e.criterion_name for e in result.evaluations if not e.passed]


@pytest.mark.parametrize("coverage, passed", [(0.0, True), (1.0, True), (0.5, True), (-0.01, False), (1.01, False)])
def test_coverage_is_valid_between_zero_and_one_inclusive(coverage, passed):
  assert RubricEvaluator._check_coverage(inventory(overall_coverage=coverage)).passed is passed


def test_a_complete_improvement_scores_everything_with_the_weights_of_each_criterion():
  result = RubricEvaluator.evaluate_improvement(improvement())
  assert [e.awarded_weight for e in result.evaluations] == [20.0, 10.0, 25.0, 15.0, 30.0]
  assert result.score == 100.0 and result.approved and result.missing_requirements == []


@pytest.mark.parametrize(
  "over, criterion",
  [
    ({"problem_statement": "p" * 19}, "Claridad de Problema y Objetivo"),
    ({"problem_statement": " " * 10 + "p" * 19}, "Claridad de Problema y Objetivo"),
    ({"business_objective": "o" * 14}, "Claridad de Problema y Objetivo"),
    ({"actors": []}, "Actores Identificados"),
    ({"main_flow": ["1", "2"]}, "Completitud del Flujo Principal"),
    ({"alternate_flows": []}, "Manejo de Flujos Alternos y Casos Borde"),
    ({"acceptance_criteria": []}, "Criterios de Aceptación Gherkin"),
    ({"acceptance_criteria": [GherkinScenario(title="x", given=[], when=["w"], then=["t"])]}, "Criterios de Aceptación Gherkin"),
    ({"acceptance_criteria": [GherkinScenario(title="x", given=["g"], when=[], then=["t"])]}, "Criterios de Aceptación Gherkin"),
    ({"acceptance_criteria": [GherkinScenario(title="x", given=["g"], when=["w"], then=[])]}, "Criterios de Aceptación Gherkin"),
  ],
)
def test_each_missing_improvement_requirement_fails_only_its_criterion(over, criterion):
  result = RubricEvaluator.evaluate_improvement(improvement(**over))
  assert failing(result) == [criterion]
  assert result.score == 100.0 - next(e.max_weight for e in result.evaluations if not e.passed)
  assert result.missing_requirements == [next(e.feedback for e in result.evaluations if not e.passed)]


def test_the_improvement_passes_at_the_exact_lengths_and_one_scenario():
  assert failing(RubricEvaluator.evaluate_improvement(improvement(main_flow=["1", "2", "3"], actors=["a"]))) == []


def test_one_incomplete_scenario_among_complete_ones_fails_the_criterion():
  complete = GherkinScenario(title="ok", given=["g"], when=["w"], then=["t"])
  broken = GherkinScenario(title="bad", given=["g"], when=["w"], then=[])
  assert failing(RubricEvaluator.evaluate_improvement(improvement(acceptance_criteria=[complete, broken]))) == [
    "Criterios de Aceptación Gherkin"
  ]


def test_a_complete_inventory_scores_everything():
  result = RubricEvaluator.evaluate_inventory(inventory())
  assert [e.awarded_weight for e in result.evaluations] == [40.0, 25.0, 20.0, 15.0]
  assert result.approved


@pytest.mark.parametrize(
  "over, criterion",
  [
    ({"modules": []}, "Estructura de Módulos y Componentes"),
    ({"modules": [InventoryModule(module_id="m", name="Auth", description="d")]}, "Estructura de Módulos y Componentes"),
    ({"identified_risks": []}, "Matriz de Riesgos Identificados"),
    ({"overall_coverage": 1.5}, "Métrica de Cobertura Global"),
  ],
)
def test_each_missing_inventory_requirement_fails_its_criterion(over, criterion):
  assert criterion in failing(RubricEvaluator.evaluate_inventory(inventory(**over)))


@pytest.mark.parametrize("name, description", [("", "Form"), ("   ", "Form"), ("Login", ""), ("Login", "  ")])
def test_a_component_without_name_or_description_fails_the_details(name, description):
  module = InventoryModule(module_id="m", name="Auth", description="d", components=[component(), component(name, description)])
  result = RubricEvaluator.evaluate_inventory(inventory(modules=[module]))
  assert failing(result) == ["Detalle de Componentes y Dependencias"]


def test_approval_starts_at_the_threshold():
  result = RubricEvaluator.evaluate_improvement(improvement(actors=[]), threshold=90.0)
  assert (result.score, result.threshold, result.approved) == (90.0, 90.0, True)
  assert RubricEvaluator.evaluate_improvement(improvement(actors=[]), threshold=90.1).approved is False
