"""Local size suggestions. Keep predictions separate from source metadata."""
from .semantic_model import SemanticModelError, VECTOR_LENGTH


# In order of increasing subject size. An insert, POV or two-shot describes
# something different and can be true at several points on this scale.
SIZES = (
    "Extreme wide shot", "Wide shot", "Full shot", "Medium wide shot",
    "Medium shot", "Medium close-up", "Close-up", "Extreme close-up",
)


def _standardize(scores):
    # The relative scale of CLIP similarities varies from one photo to another.
    return (scores - scores.mean()) / max(float(scores.std()), 1e-6)


def _local_scores(np, target, examples):
    """Fit a small regularized linear model in memory for this one request."""
    rows = [(SIZES.index(label), vector) for label, vector in examples if label in SIZES]
    if len(rows) < 16:
        return 0
    labels = np.array([label for label, _ in rows])
    x = np.asarray([vector for _, vector in rows], dtype=np.float64)
    # A stale or malformed cache entry must not contaminate the whole fit.
    norms = np.linalg.norm(x, axis=1)
    valid = (norms > 0.99) & (norms < 1.01)
    x, labels = x[valid], labels[valid]
    if len(x) < 16 or len(set(labels)) < 3:
        return 0

    mean = x.mean(axis=0)
    x -= mean
    indicators = np.eye(len(SIZES))[labels]
    # Ridge with a unit penalty for unit-norm embeddings. Solve only one
    # right-hand side. This matrix never exceeds VECTOR_LENGTH squared.
    projection = np.linalg.solve(x.T @ x + np.eye(VECTOR_LENGTH), target - mean)
    scores = (x @ projection) @ indicators
    # Adjacent sizes are more interchangeable than opposite ends of the scale.
    positions = np.arange(len(SIZES))
    expected = float(scores @ positions + labels.mean())
    proximity = -abs(positions - expected)
    # Fade in local evidence as the workspace gains more labeled examples.
    weight = min(1.0, len(x) / 256)
    return weight * (2 * _standardize(scores) + 1.4 * _standardize(proximity))


def suggest(vector, examples, model):
    """Rank three choices from image content, without using the target label."""
    # encode_text checks the installed package and optional runtime first.
    prompts = [model.encode_text(f"A film still, {size.lower()}.") for size in SIZES]
    import numpy as np

    target = np.asarray(vector, dtype=np.float64)
    if target.shape != (VECTOR_LENGTH,) or not 0.99 < np.linalg.norm(target) < 1.01:
        raise SemanticModelError("This still has no usable image features. Try another still.")
    visual = np.asarray(prompts) @ target
    scores = _standardize(visual) + _local_scores(np, target, examples)
    return [SIZES[i] for i in np.argsort(-scores, kind="stable")[:3]]
