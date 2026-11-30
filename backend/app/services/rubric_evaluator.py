"""Deterministic Rubric Evaluator enforcing quality gates before artifact rendering."""

from __future__ import annotations

from typing import List
from pydantic import BaseModel, Field

from app.schemas.artifacts.functional_improvement import FunctionalImprovementArtifact
from app.schemas.artifacts.functional_inventory import FunctionalInventoryArtifact


class CriterionEvaluation(BaseModel):
    """Evaluation result for an individual rubric criterion."""

    criterion_name: str
    max_weight: float
    awarded_weight: float
    passed: bool
    feedback: str


class RubricEvaluationResult(BaseModel):
    """Overall outcome of a rubric assessment."""

    artifact_id: str
    score: float
    threshold: float
    approved: bool
    evaluations: List[CriterionEvaluation] = Field(default_factory=list)
    missing_requirements: List[str] = Field(default_factory=list)


class RubricEvaluator:
    """Evaluates generated artifacts against deterministic business criteria."""

    @classmethod
    def evaluate_improvement(
        cls, artifact: FunctionalImprovementArtifact, threshold: float = 75.0
    ) -> RubricEvaluationResult:
        evals = [
            cls._check_problem_objective(artifact),
            cls._check_actors(artifact),
            cls._check_main_flow(artifact),
            cls._check_alternate_flows(artifact),
            cls._check_acceptance_criteria(artifact),
        ]
        return cls._build_result(artifact.artifact_id, evals, threshold)

    @classmethod
    def evaluate_inventory(
        cls, artifact: FunctionalInventoryArtifact, threshold: float = 75.0
    ) -> RubricEvaluationResult:
        evals = [
            cls._check_modules_components(artifact),
            cls._check_component_details(artifact),
            cls._check_risks(artifact),
            cls._check_coverage(artifact),
        ]
        return cls._build_result(artifact.artifact_id, evals, threshold)

    @staticmethod
    def _build_result(
        artifact_id: str, evaluations: List[CriterionEvaluation], threshold: float
    ) -> RubricEvaluationResult:
        score = sum(e.awarded_weight for e in evaluations)
        missing = [e.feedback for e in evaluations if not e.passed]
        return RubricEvaluationResult(
            artifact_id=artifact_id,
            score=score,
            threshold=threshold,
            approved=score >= threshold,
            evaluations=evaluations,
            missing_requirements=missing,
        )

    _CRITERIA = {
        "problem": ("Claridad de Problema y Objetivo", 20.0, "El problema y objetivo de negocio deben describirse con detalle suficiente."),
        "actors": ("Actores Identificados", 10.0, "Debe definirse al menos un actor o rol funcional involucrado."),
        "main_flow": ("Completitud del Flujo Principal", 25.0, "El flujo principal debe contener al menos 3 pasos secuenciales claros."),
        "alternates": ("Manejo de Flujos Alternos y Casos Borde", 15.0, "Debe especificarse al menos un flujo alterno o excepción."),
        "gherkin": ("Criterios de Aceptación Gherkin", 30.0, "Debe incluir al menos un escenario Gherkin con cláusulas Dado/Cuando/Entonces completas."),
        "modules": ("Estructura de Módulos y Componentes", 40.0, "Debe registrar al menos un módulo con componentes clasificados."),
        "details": ("Detalle de Componentes y Dependencias", 25.0, "Todos los componentes deben contar con nombre y descripción válidos."),
        "risks": ("Matriz de Riesgos Identificados", 20.0, "Debe enumerarse al menos un riesgo operativo o técnico detectado."),
        "coverage": ("Métrica de Cobertura Global", 15.0, "El porcentaje de cobertura debe ser un valor válido entre 0.0 y 1.0."),
    }

    @classmethod
    def _criterion(cls, key: str, passed: bool) -> CriterionEvaluation:
        name, weight, failure = cls._CRITERIA[key]
        return CriterionEvaluation(
            criterion_name=name,
            max_weight=weight,
            awarded_weight=weight if passed else 0.0,
            passed=passed,
            feedback="Cumplido" if passed else failure,
        )

    @classmethod
    def _check_problem_objective(cls, art: FunctionalImprovementArtifact) -> CriterionEvaluation:
        passed = len(art.problem_statement.strip()) >= 20 and len(art.business_objective.strip()) >= 15
        return cls._criterion("problem", passed)

    @classmethod
    def _check_actors(cls, art: FunctionalImprovementArtifact) -> CriterionEvaluation:
        return cls._criterion("actors", len(art.actors) >= 1)

    @classmethod
    def _check_main_flow(cls, art: FunctionalImprovementArtifact) -> CriterionEvaluation:
        return cls._criterion("main_flow", len(art.main_flow) >= 3)

    @classmethod
    def _check_alternate_flows(cls, art: FunctionalImprovementArtifact) -> CriterionEvaluation:
        return cls._criterion("alternates", len(art.alternate_flows) >= 1)

    @classmethod
    def _check_acceptance_criteria(cls, art: FunctionalImprovementArtifact) -> CriterionEvaluation:
        complete = all(c.given and c.when and c.then for c in art.acceptance_criteria)
        return cls._criterion("gherkin", bool(art.acceptance_criteria) and complete)

    @classmethod
    def _check_modules_components(cls, art: FunctionalInventoryArtifact) -> CriterionEvaluation:
        return cls._criterion("modules", bool(art.modules) and art.total_components >= 1)

    @classmethod
    def _check_component_details(cls, art: FunctionalInventoryArtifact) -> CriterionEvaluation:
        components = [c for m in art.modules for c in m.components]
        named = all(c.name.strip() and c.description.strip() for c in components)
        return cls._criterion("details", bool(components) and named)

    @classmethod
    def _check_risks(cls, art: FunctionalInventoryArtifact) -> CriterionEvaluation:
        return cls._criterion("risks", len(art.identified_risks) >= 1)

    @classmethod
    def _check_coverage(cls, art: FunctionalInventoryArtifact) -> CriterionEvaluation:
        return cls._criterion("coverage", 0.0 <= art.overall_coverage <= 1.0)
