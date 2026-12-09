# Pure summary builder for separability analysis. Kept free of application/EE
# imports so it can be unit-tested without initializing Earth Engine.

GOOD_TD = 1.8
WEAK_TD = 1.0
LOW_PIXEL_COUNT = 5

# Same thresholds as luma_ge sample_quality.separability_level('SILHOUETTE').
GOOD_SILHOUETTE = 0.5
WEAK_SILHOUETTE = 0.25


def _overall_label(mean_td):
    if mean_td >= GOOD_TD:
        return 'good'
    if mean_td >= WEAK_TD:
        return 'med'
    return 'poor'


def _class_coverage(uploaded_classes, pixel_counts, analyzed_class_ids):
    """
    -> (classes_dropped, low_sample_classes): the uploaded classes the analysis
    could not use, and those it ran on very few pixels.
    """
    classes_dropped = [
        {
            'class_id': c['class_id'],
            'class_name': c['class_name'],
            'reason': 'no valid pixels (masked/cloud-covered imagery at sample locations)',
        }
        for c in uploaded_classes if c['class_id'] not in analyzed_class_ids
    ]

    low_sample_classes = [
        {
            'class_id': c['class_id'],
            'class_name': c['class_name'],
            'pixels': int(pixel_counts.get(c['class_id'], 0)),
        }
        for c in uploaded_classes
        if c['class_id'] in analyzed_class_ids
        and pixel_counts.get(c['class_id'], 0) < LOW_PIXEL_COUNT
    ]

    return classes_dropped, low_sample_classes


def build_summary(uploaded_classes, pixel_counts, sep_df):
    """
    The step 3 score, measured with Transformed Divergence.

    uploaded_classes: [{'class_id': int, 'class_name': str}] from the session's
        training data (every class the user provided)
    pixel_counts: {class_id(int): extracted pixel count} after sampleRegions
    sep_df: DataFrame from luma_ge get_separability_df (Class*_ID are strings)
    """
    if sep_df.empty:
        return None

    mean_td = float(sep_df['TD_Distance'].mean())

    good_pairs = int((sep_df['TD_Distance'] >= GOOD_TD).sum())
    weak_pairs = int(((sep_df['TD_Distance'] >= WEAK_TD) & (sep_df['TD_Distance'] < GOOD_TD)).sum())
    poor_pairs = int((sep_df['TD_Distance'] < WEAK_TD).sum())

    problem_df = sep_df[sep_df['TD_Distance'] < GOOD_TD]

    analyzed_class_ids = {int(c) for c in set(sep_df['Class1_ID']).union(sep_df['Class2_ID'])}
    problem_class_ids = {int(c) for c in set(problem_df['Class1_ID']).union(problem_df['Class2_ID'])}

    classes_dropped, low_sample_classes = _class_coverage(
        uploaded_classes, pixel_counts, analyzed_class_ids
    )

    problem_pairs = []
    for _, row in problem_df.iterrows():
        problem_pairs.append({
            'Class1_ID': str(row['Class1_ID']),
            'Class1_Name': str(row['Class1_Name']),
            'Class2_ID': str(row['Class2_ID']),
            'Class2_Name': str(row['Class2_Name']),
            'TD_Distance': float(row['TD_Distance']),
            'Separability_Level': str(row['Separability_Level'])
        })

    return {
        'mean_td': round(mean_td, 2),
        'overall': _overall_label(mean_td),
        'pair_counts': {
            'good': good_pairs,
            'weak': weak_pairs,
            'poor': poor_pairs,
            'total': int(len(sep_df))
        },
        'classes_good': len(analyzed_class_ids) - len(problem_class_ids),
        'classes_total': len(uploaded_classes),
        'classes_analyzed': len(analyzed_class_ids),
        'classes_dropped': classes_dropped,
        'low_sample_classes': low_sample_classes,
        'problem_pairs': problem_pairs
    }


def silhouette_label(score):
    if score >= GOOD_SILHOUETTE:
        return 'good'
    if score >= WEAK_SILHOUETTE:
        return 'med'
    return 'poor'


def build_silhouette_summary(uploaded_classes, pixel_counts, analysis):
    """
    The shape of build_summary(), measured with the silhouette score
    instead of Transformed Divergence. Step 4 uses it to tell whether the
    predictors helped (see build_comparison()).

    uploaded_classes, pixel_counts: as for build_summary()
    analysis: result of luma_ge sample_quality.compute_silhouette_analysis()

    A class is good when its own mean silhouette is. A pair is counted by the
    silhouette of its two classes alone (the analysis' pairwise matrix).
    -> None when the analysis scored no class.
    """
    per_class_df = analysis.get('per_class_df')
    if per_class_df is None or per_class_df.empty:
        return None

    overall = float(analysis['overall_score'])

    class_scores = {
        int(row['Class_ID']): float(row['Mean_Silhouette'])
        for _, row in per_class_df.iterrows()
    }

    # Each pair once: the matrix is symmetric, with 0.0 on its diagonal.
    matrix = analysis.get('pairwise_matrix') or {}
    keys = list(matrix)
    pair_levels = [
        silhouette_label(float(matrix[a][b]))
        for index, a in enumerate(keys)
        for b in keys[index + 1:]
    ]

    classes_dropped, low_sample_classes = _class_coverage(
        uploaded_classes, pixel_counts, set(class_scores)
    )

    return {
        'metric': 'silhouette',
        'score': round(overall, 3),
        'overall': silhouette_label(overall),
        'pair_counts': {
            'good': pair_levels.count('good'),
            'weak': pair_levels.count('med'),
            'poor': pair_levels.count('poor'),
            'total': len(pair_levels),
        },
        'classes_good': sum(1 for score in class_scores.values() if score >= GOOD_SILHOUETTE),
        'classes_total': len(uploaded_classes),
        'classes_analyzed': len(class_scores),
        'classes_dropped': classes_dropped,
        'low_sample_classes': low_sample_classes,
        'samples_analyzed': int(analysis.get('samples_analyzed') or 0),
    }


def build_comparison(band_sets, td_summaries, silhouette_summaries):
    """
    Before/after view of separability for the predictor step.

    band_sets: {'composite': [bands], 'with_predictors': [bands]}, before first
    td_summaries: {set key: build_summary(...) on that set's bands, or None}
    silhouette_summaries: {set key: build_silhouette_summary(...) on that
        set's bands, or None}

    'td' is the score shown for a set. TD can only rise when bands are added,
    so the change that says whether the predictors helped is taken from the
    silhouette score (computed on standardized features), which is comparable
    across sets.
    """
    sets = [
        {
            'key': key,
            'bands': list(bands),
            'num_bands': len(bands),
            'td': td_summaries.get(key),
            'silhouette': silhouette_summaries.get(key),
        }
        for key, bands in band_sets.items()
    ]

    change = None
    if len(sets) >= 2 and sets[0]['silhouette'] and sets[-1]['silhouette']:
        change = round(sets[-1]['silhouette']['score'] - sets[0]['silhouette']['score'], 3)

    return {'sets': sets, 'silhouette_change': change}
