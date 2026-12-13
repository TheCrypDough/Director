"""Synthetic framing examples with no model download or workspace access."""
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from director.framing_suggestions import SIZES, suggest
from director.semantic_model import SemanticModelError, VECTOR_LENGTH


def axis(position):
    values = [0.0] * VECTOR_LENGTH
    values[position] = 1.0
    return tuple(values)


class PromptModel:
    def __init__(self):
        self.calls = []

    def encode_text(self, text):
        self.calls.append(text)
        return axis([f"A film still, {label.lower()}." for label in SIZES].index(text))


class ModelFailureTests(TestCase):
    def test_unavailable_runtime_propagates_without_guessing(self):
        class Offline:
            def encode_text(self, text):
                raise SemanticModelError("Install the search model.", 503)

        with self.assertRaisesRegex(SemanticModelError, "Install the search model"):
            suggest(axis(0), [], Offline())


@skipUnless(find_spec("numpy"), "Requires the optional image search runtime")
class FramingTests(TestCase):
    def test_new_library_uses_fixed_prompts_and_returns_distinct_choices(self):
        model = PromptModel()
        target = tuple(0.8 * a + 0.6 * b for a, b in zip(axis(5), axis(6)))
        result = suggest(target, [], model)
        self.assertEqual(result[:2], ["Medium close-up", "Close-up"])
        self.assertEqual(len(set(result)), 3)
        self.assertEqual(len(model.calls), len(SIZES))
        self.assertEqual(suggest(target, [], model), result)

    def test_no_invented_label_from_bad_features(self):
        for target in [axis(-1)[:-1], [0.0] * VECTOR_LENGTH, [float("nan")] * VECTOR_LENGTH]:
            with self.assertRaises(SemanticModelError):
                suggest(target, [], PromptModel())

    def test_unsupported_sparse_or_single_size_evidence_does_not_override_image(self):
        target = axis(6)
        visual = suggest(target, [], PromptModel())
        for rows in [
            [("Insert shot", target)] * 30,
            [(SIZES[0], target)] * 200,
            [(SIZES[i], axis(i)) for i in range(8)],
            [(SIZES[i], [float("inf")] * VECTOR_LENGTH) for i in range(8)] * 3,
        ]:
            self.assertEqual(suggest(target, rows, PromptModel()), visual)

    def test_local_examples_can_change_rank_and_do_not_leak_to_next_workspace(self):
        # The text encoder is ambiguous here. Only local image examples can
        # disambiguate these eight independent appearance clusters.
        target = axis(20)
        examples = [(SIZES[i], axis(14 + i)) for i in range(8)] * 32
        model = PromptModel()
        initial = suggest(target, [], model)
        self.assertNotIn("Close-up", initial)
        result = suggest(target, examples, model)
        self.assertEqual(result[0], "Close-up")
        self.assertEqual(set(result[1:]), {"Medium close-up", "Extreme close-up"})
        self.assertEqual(suggest(target, [], model), initial)
