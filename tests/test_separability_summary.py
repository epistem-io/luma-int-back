# tests/test_separability_summary.py
#
# Run with:  venv/Scripts/python -m unittest tests.test_separability_summary
#
# Loaded by file path on purpose: importing the `application` package
# boots Flask + Earth Engine, which unit tests must not do.

import importlib.util
import os
import unittest

import numpy as np
import pandas as pd

_MODULE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'application', 'logic', 'luma', 'separability_summary.py',
)
_spec = importlib.util.spec_from_file_location('separability_summary', _MODULE_PATH)
separability_summary = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(separability_summary)

build_silhouette_summary = separability_summary.build_silhouette_summary
build_comparison = separability_summary.build_comparison

CLASSES = [
    {'class_id': 1, 'class_name': 'Forest'},
    {'class_id': 2, 'class_name': 'Water'},
    {'class_id': 3, 'class_name': 'Crop'},
    {'class_id': 4, 'class_name': 'Mangrove'},
]


def analysis(class_scores, pair_scores, overall=0.4, samples=120):
    """A compute_silhouette_analysis() result with the given scores."""
    ids = sorted(class_scores)
    matrix = {str(a): {} for a in ids}
    for a in ids:
        for b in ids:
            key = (min(a, b), max(a, b))
            matrix[str(a)][str(b)] = 0.0 if a == b else pair_scores[key]

    return {
        'overall_score': overall,
        'per_class_df': pd.DataFrame([
            {'Class_ID': class_id, 'Mean_Silhouette': score}
            for class_id, score in class_scores.items()
        ]),
        'pairwise_matrix': matrix,
        'bands_used': ['BLUE', 'GREEN'],
        'samples_analyzed': samples,
    }


class BuildSilhouetteSummaryTest(unittest.TestCase):
    def setUp(self):
        self.summary = build_silhouette_summary(
            CLASSES,
            {1: 40, 2: 40, 3: 3},
            analysis(
                {1: 0.62, 2: 0.55, 3: 0.1},
                {(1, 2): 0.7, (1, 3): 0.3, (2, 3): 0.05},
                overall=0.4237,
            ),
        )

    def test_overall_level_follows_the_silhouette_thresholds(self):
        self.assertEqual(self.summary['metric'], 'silhouette')
        self.assertEqual(self.summary['score'], 0.424)
        self.assertEqual(self.summary['overall'], 'med')

    def test_counts_each_pair_once_by_its_level(self):
        self.assertEqual(
            self.summary['pair_counts'],
            {'good': 1, 'weak': 1, 'poor': 1, 'total': 3},
        )

    def test_a_class_is_good_by_its_own_mean_silhouette(self):
        self.assertEqual(self.summary['classes_good'], 2)
        self.assertEqual(self.summary['classes_analyzed'], 3)
        self.assertEqual(self.summary['classes_total'], 4)

    def test_reports_classes_without_pixels_and_with_few(self):
        self.assertEqual(
            [c['class_id'] for c in self.summary['classes_dropped']], [4]
        )
        self.assertEqual(
            self.summary['low_sample_classes'],
            [{'class_id': 3, 'class_name': 'Crop', 'pixels': 3}],
        )

    def test_keeps_the_number_of_samples_scored(self):
        self.assertEqual(self.summary['samples_analyzed'], 120)

    def test_is_none_when_no_class_was_scored(self):
        empty = {
            'overall_score': 0.0,
            'per_class_df': pd.DataFrame(),
            'pairwise_matrix': {},
            'bands_used': [],
            'samples_analyzed': 0,
        }
        self.assertIsNone(build_silhouette_summary(CLASSES, {}, empty))


class BuildComparisonTest(unittest.TestCase):
    BAND_SETS = {
        'composite': ['BLUE', 'GREEN'],
        'with_predictors': ['BLUE', 'GREEN', 'NDVI'],
    }
    TD = {'composite': {'mean_td': 1.47}, 'with_predictors': {'mean_td': 1.67}}

    def test_change_is_after_minus_before(self):
        comparison = build_comparison(
            self.BAND_SETS,
            self.TD,
            {'composite': {'score': 0.212}, 'with_predictors': {'score': 0.45}},
        )

        self.assertEqual(comparison['silhouette_change'], 0.238)
        self.assertEqual(
            [(s['key'], s['num_bands']) for s in comparison['sets']],
            [('composite', 2), ('with_predictors', 3)],
        )
        self.assertEqual(comparison['sets'][1]['silhouette'], {'score': 0.45})

    def test_each_set_carries_its_td_score(self):
        comparison = build_comparison(
            self.BAND_SETS,
            self.TD,
            {'composite': {'score': 0.2}, 'with_predictors': {'score': 0.2}},
        )

        self.assertEqual(
            [s['td'] for s in comparison['sets']],
            [{'mean_td': 1.47}, {'mean_td': 1.67}],
        )

    def test_change_comes_from_the_silhouette_not_from_td(self):
        # TD rose with the extra band; the silhouette score fell.
        comparison = build_comparison(
            self.BAND_SETS,
            self.TD,
            {'composite': {'score': 0.4}, 'with_predictors': {'score': 0.31}},
        )

        self.assertEqual(comparison['silhouette_change'], -0.09)

    def test_no_change_without_both_sides(self):
        comparison = build_comparison(
            self.BAND_SETS,
            self.TD,
            {'composite': None, 'with_predictors': {'score': 0.45}},
        )

        self.assertIsNone(comparison['silhouette_change'])


class EngineOutputTest(unittest.TestCase):
    """The summary reads what luma_ge's compute_silhouette_analysis really returns."""

    def test_summarises_the_engine_result(self):
        try:
            from luma_ge.sample_data_quality import sample_quality
        except Exception as error:  # pragma: no cover
            self.skipTest('luma_ge is not importable here: {}'.format(error))

        # Built without __init__, which needs an initialized Earth Engine.
        analyzer = sample_quality.__new__(sample_quality)
        analyzer.class_property = 'class_id'
        analyzer.class_name_property = 'class_name'
        analyzer.band_names = ['BLUE', 'GREEN', 'NDVI']
        analyzer.class_mapping = {1: 'Forest', 2: 'Water', 3: 'Crop'}

        # Forest and Water are far apart; Crop sits on top of Forest.
        rng = np.random.RandomState(7)
        centres = {1: (0.0, 0.0, 0.0), 2: (10.0, 10.0, 10.0), 3: (0.2, 0.1, 0.0)}
        rows = []
        for class_id, centre in centres.items():
            for _ in range(40):
                blue, green, ndvi = rng.normal(centre, 0.5)
                rows.append({
                    'class_id': class_id,
                    'class_name': analyzer.class_mapping[class_id],
                    'BLUE': blue, 'GREEN': green, 'NDVI': ndvi,
                })
        frame = pd.DataFrame(rows)

        summary = build_silhouette_summary(
            CLASSES[:3],
            {1: 40, 2: 40, 3: 40},
            analyzer.compute_silhouette_analysis(frame, bands=['BLUE', 'GREEN', 'NDVI']),
        )

        self.assertEqual(summary['classes_analyzed'], 3)
        self.assertEqual(summary['pair_counts']['total'], 3)
        self.assertEqual(summary['samples_analyzed'], 120)
        # Water is apart from both others; Forest and Crop overlap.
        self.assertEqual(summary['pair_counts']['good'], 2)
        self.assertEqual(summary['pair_counts']['poor'], 1)
        self.assertEqual(summary['classes_good'], 1)
        self.assertEqual(summary['classes_dropped'], [])
        self.assertTrue(-1.0 <= summary['score'] <= 1.0)


if __name__ == '__main__':
    unittest.main()
