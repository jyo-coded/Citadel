from __future__ import annotations


def curve(x: float, points: list[tuple[float, float]]) -> float:
    """Piecewise-linear interpolation through (x, score) points, clamped at both ends."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def shrink(score: float, confidence: float, neutral: float = 50.0) -> float:
    """Pull a score toward neutral when there is little evidence (confidence in [0, 1])."""
    confidence = max(0.0, min(1.0, confidence))
    return neutral + (score - neutral) * confidence


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))
