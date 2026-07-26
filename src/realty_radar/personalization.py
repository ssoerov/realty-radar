from __future__ import annotations

import math
from dataclasses import replace
from typing import Dict, Mapping, Optional, Sequence

from realty_radar.models import (
    ScoreBreakdown,
    SearchProfile,
)
from realty_radar.ranking import rank_listing
from realty_radar.storage import RankingModelRecord, Storage

FEATURES = (
    "price",
    "area",
    "location",
    "transit",
    "freshness",
    "price_per_sqm",
)
BIAS = "__bias__"


class PersonalizedRanker:
    """Deterministic logistic reranker trained from explicit user feedback."""

    def __init__(
        self,
        storage: Storage,
        min_samples: int = 6,
        max_blend: float = 0.35,
        learning_rate: float = 0.15,
        epochs: int = 200,
    ):
        self.storage = storage
        self.min_samples = min_samples
        self.max_blend = max_blend
        self.learning_rate = learning_rate
        self.epochs = epochs

    def train(self, profile: SearchProfile) -> Optional[RankingModelRecord]:
        samples = []
        labels = []
        for feedback in self.storage.feedback_records(profile.id):
            label = _label(feedback.action)
            if label is None:
                continue
            base = rank_listing(
                feedback.listing,
                profile.ranking,
                profile.filters,
            )
            samples.append(_features(base))
            labels.append(label)
        if len(samples) < self.min_samples or not any(labels) or all(labels):
            return None
        weights = _fit_logistic(
            samples,
            labels,
            learning_rate=self.learning_rate,
            epochs=self.epochs,
        )
        self.storage.save_ranking_model(profile.id, len(samples), weights)
        return self.storage.get_ranking_model(profile.id)

    def rerank(
        self,
        profile_id: str,
        base: ScoreBreakdown,
    ) -> ScoreBreakdown:
        model = self.storage.get_ranking_model(profile_id)
        if model is None or model.sample_count < self.min_samples:
            return base
        probability = _predict(model.weights, _features(base))
        maturity = min(1.0, model.sample_count / max(1, self.min_samples * 3))
        blend = self.max_blend * maturity
        total = round(base.total * (1 - blend) + probability * 100 * blend, 1)
        components = dict(base.components)
        components["personalization"] = round(probability * 100, 1)
        explanation = tuple(base.explanation) + (
            "персонализация: {:.0f}/100".format(probability * 100),
        )
        return replace(
            base,
            total=max(0.0, min(100.0, total)),
            components=components,
            explanation=explanation,
        )


def _fit_logistic(
    samples: Sequence[Mapping[str, float]],
    labels: Sequence[int],
    learning_rate: float,
    epochs: int,
) -> Mapping[str, float]:
    weights: Dict[str, float] = {name: 0.0 for name in FEATURES}
    weights[BIAS] = 0.0
    count = max(1, len(samples))
    for _ in range(epochs):
        gradients: Dict[str, float] = {name: 0.0 for name in weights}
        for sample, label in zip(samples, labels):
            error = _predict(weights, sample) - label
            gradients[BIAS] += error
            for name in FEATURES:
                gradients[name] += error * sample.get(name, 0.0)
        for name in weights:
            regularization = 0.0 if name == BIAS else 0.01 * weights[name]
            weights[name] -= learning_rate * (gradients[name] / count + regularization)
    return {name: round(value, 8) for name, value in weights.items()}


def _predict(weights: Mapping[str, float], sample: Mapping[str, float]) -> float:
    value = weights.get(BIAS, 0.0) + sum(
        weights.get(name, 0.0) * sample.get(name, 0.0) for name in FEATURES
    )
    value = max(-30.0, min(30.0, value))
    return 1.0 / (1.0 + math.exp(-value))


def _features(score: ScoreBreakdown) -> Mapping[str, float]:
    return {
        name: max(0.0, min(1.0, float(score.components.get(name, 0.0)) / 100))
        for name in FEATURES
    }


def _label(action: str) -> Optional[int]:
    if action == "like":
        return 1
    if action in ("dislike", "hide"):
        return 0
    return None
