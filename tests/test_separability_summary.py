# tests/test_separability_summary.py
#
# Run with:  venv/Scripts/python -m unittest tests.test_separability_summary
#
# Loaded by file path on purpose: importing the `application` package
# boots Flask + Earth Engine, which unit tests must not do.

import importlib.util
import os
import unittest

_MODULE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'application', 'logic', 'luma', 'separability_summary.py',
)
_spec = importlib.util.spec_from_file_location('separability_summary', _MODULE_PATH)
separability_summary = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(separability_summary)

small_sample_pairs = separability_summary.small_sample_pairs

CLASSES = [
    {'class_id': 1, 'class_name': 'Forest'},
    {'class_id': 2, 'class_name': 'Rubber'},
    {'class_id': 3, 'class_name': 'Water'},
]


def _analysis(scores):
    """compute_silhouette_analysis() result for {(class a, class b): score}."""
    class_ids = sorted({class_id for pair in scores for class_id in pair})
    matrix = {str(a): {str(b): 0.0 for b in class_ids} for a in class_ids}
    for (a, b), score in scores.items():
        matrix[str(a)][str(b)] = score
        matrix[str(b)][str(a)] = score
    return {'pairwise_matrix': matrix}


def _names(pairs):
    return [(pair['Class1_Name'], pair['Class2_Name']) for pair in pairs]


class SmallSamplePairsTest(unittest.TestCase):
    def test_lists_pairs_below_good_least_separable_first(self):
        pairs = small_sample_pairs(
            _analysis({(1, 2): 0.6, (1, 3): 0.1, (2, 3): -0.2}),
            CLASSES,
            {1: 4, 2: 4, 3: 4},
        )

        self.assertEqual(_names(pairs), [('Rubber', 'Water'), ('Forest', 'Water')])
        self.assertEqual(pairs[0], {
            'Class1_ID': '2',
            'Class1_Name': 'Rubber',
            'Class2_ID': '3',
            'Class2_Name': 'Water',
            'Silhouette_Score': -0.2,
        })

    def test_score_at_the_good_threshold_is_not_listed(self):
        pairs = small_sample_pairs(_analysis({(1, 2): 0.5}), CLASSES, {1: 4, 2: 4})

        self.assertEqual(pairs, [])

    def test_pair_of_two_classes_with_enough_pixels_is_left_to_td(self):
        pairs = small_sample_pairs(
            _analysis({(1, 2): 0.1, (1, 3): 0.2, (2, 3): 0.3}),
            CLASSES,
            {1: 40, 2: 30, 3: 4},
        )

        self.assertEqual(_names(pairs), [('Forest', 'Water'), ('Rubber', 'Water')])

    def test_pair_td_already_lists_is_left_out(self):
        td_problem_pairs = [{'Class1_ID': '3', 'Class2_ID': '1'}]

        pairs = small_sample_pairs(
            _analysis({(1, 2): 0.1, (1, 3): 0.2, (2, 3): 0.9}),
            CLASSES,
            {1: 4, 2: 4, 3: 4},
            td_problem_pairs,
        )

        self.assertEqual(_names(pairs), [('Forest', 'Rubber')])

    def test_pair_with_too_few_pixels_to_score_is_left_out(self):
        # luma_ge gives a pair 0.0 when it holds fewer than three pixels.
        pairs = small_sample_pairs(
            _analysis({(1, 2): 0.0, (1, 3): 0.0, (2, 3): 0.0}),
            CLASSES,
            {1: 1, 2: 1, 3: 2},
        )

        self.assertEqual(_names(pairs), [('Forest', 'Water'), ('Rubber', 'Water')])

    def test_nothing_to_compare_gives_no_pairs(self):
        self.assertEqual(small_sample_pairs({'pairwise_matrix': {}}, CLASSES, {}), [])


if __name__ == '__main__':
    unittest.main()
