"""FSRS-6 scheduling, standard library only (design section 4.8).

This is the forgetting curve the owner asked for: a modern, fitted version of
the Ebbinghaus curve. Retrievability after t days with stability S is

    R(t, S) = (1 + F * t / S) ** -w20,   F = 0.9 ** (-1 / w20) - 1

so R(S, S) = 0.9: stability is the number of days until recall falls to 90%.

kb uses the published FSRS-6 default parameters, no learning steps and no
interval fuzz, so a schedule is a pure function of the review history. The
weights can be pinned in `kb.json` `review.weights` (21 numbers, for example
from an optimizer run elsewhere).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

DEFAULT_WEIGHTS: tuple[float, ...] = (
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
)
RATINGS = {"again": 1, "hard": 2, "good": 3, "easy": 4}
STABILITY_MIN = 0.001
MAX_INTERVAL = 36500


@dataclass(frozen=True)
class Card:
    stability: float
    difficulty: float


class Scheduler:
    def __init__(self, weights: tuple[float, ...] | list[float] | None = None, desired_retention: float = 0.9) -> None:
        w = tuple(float(x) for x in (weights or DEFAULT_WEIGHTS))
        if len(w) != 21:
            raise ValueError("FSRS-6 needs 21 weights")
        if not 0.5 <= desired_retention < 1:
            raise ValueError("desired_retention must be in [0.5, 1)")
        self.w = w
        self.retention = desired_retention
        self.decay = -w[20]
        self.factor = 0.9 ** (1 / self.decay) - 1

    # ---------------------------------------------------------------- curve
    def retrievability(self, elapsed_days: float, stability: float) -> float:
        return (1 + self.factor * max(elapsed_days, 0) / stability) ** self.decay

    def interval(self, stability: float) -> int:
        days = stability / self.factor * (self.retention ** (1 / self.decay) - 1)
        return int(min(max(round(days), 1), MAX_INTERVAL))

    # ---------------------------------------------------------------- state
    def _init_difficulty(self, grade: int, clamp: bool = True) -> float:
        d = self.w[4] - math.exp(self.w[5] * (grade - 1)) + 1
        return min(max(d, 1.0), 10.0) if clamp else d

    def _next_difficulty(self, d: float, grade: int) -> float:
        delta = -self.w[6] * (grade - 3)
        damped = d + delta * (10 - d) / 9
        reverted = self.w[7] * self._init_difficulty(4, clamp=False) + (1 - self.w[7]) * damped
        return min(max(reverted, 1.0), 10.0)

    def _short_term(self, s: float, grade: int) -> float:
        w = self.w
        increase = math.exp(w[17] * (grade - 3 + w[18])) * s ** -w[19]
        if grade >= 3:
            increase = max(increase, 1.0)
        return s * increase

    def _recall(self, s: float, d: float, r: float, grade: int) -> float:
        w = self.w
        hard = w[15] if grade == 2 else 1.0
        easy = w[16] if grade == 4 else 1.0
        return s * (1 + math.exp(w[8]) * (11 - d) * s ** -w[9] * (math.exp(w[10] * (1 - r)) - 1) * hard * easy)

    def _forget(self, s: float, d: float, r: float) -> float:
        w = self.w
        long_term = w[11] * d ** -w[12] * ((s + 1) ** w[13] - 1) * math.exp(w[14] * (1 - r))
        short_term = s / math.exp(w[17] * w[18])
        return min(long_term, short_term)

    def first(self, grade: int) -> Card:
        return Card(max(self.w[grade - 1], STABILITY_MIN), self._init_difficulty(grade))

    def review(self, card: Card | None, grade: int, elapsed_days: float) -> Card:
        """The card after a review graded 1-4, `elapsed_days` after the previous one."""
        if grade not in (1, 2, 3, 4):
            raise ValueError("grade must be 1 (again), 2 (hard), 3 (good) or 4 (easy)")
        if card is None:
            return self.first(grade)
        s, d = card.stability, card.difficulty
        if elapsed_days < 1:
            s2 = self._short_term(s, grade)
        else:
            r = self.retrievability(elapsed_days, s)
            s2 = self._recall(s, d, r, grade) if grade > 1 else self._forget(s, d, r)
        return Card(max(s2, STABILITY_MIN), self._next_difficulty(d, grade))
