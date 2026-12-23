# Pure summary builder for separability analysis. Kept free of application/EE
# imports so it can be unit-tested without initializing Earth Engine.

GOOD_TD = 1.8
WEAK_TD = 1.0

LOW_PIXEL_COUNT = 30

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
    """Which of the user's classes were analyzed, dropped or short of pixels."""
    return {
        'classes_total': len(uploaded_classes),
        'classes_analyzed': len(analyzed_class_ids),
        'classes_dropped': [
            {
                'class_id': c['class_id'],
                'class_name': c['class_name'],
                'reason': 'no valid pixels (masked/cloud-covered imagery at sample locations)',
            }
            for c in uploaded_classes if c['class_id'] not in analyzed_class_ids
        ],
        'low_sample_classes': [
            {
                'class_id': c['class_id'],
                'class_name': c['class_name'],
                'pixels': int(pixel_counts.get(c['class_id'], 0)),
            }
            for c in uploaded_classes
            if c['class_id'] in analyzed_class_ids
            and pixel_counts.get(c['class_id'], 0) < LOW_PIXEL_COUNT
        ],
    }


def build_summary(uploaded_classes, pixel_counts, sep_df):
    """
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
        **_class_coverage(uploaded_classes, pixel_counts, analyzed_class_ids),
        'problem_pairs': problem_pairs
    }


def silhouette_label(score):
    if score >= GOOD_SILHOUETTE:
        return 'good'
    if score >= WEAK_SILHOUETTE:
        return 'med'
    return 'poor'


def build_silhouette(analysis, uploaded_classes, pixel_counts):
    """
    Silhouette view of the same classes build_summary() scores with TD: the
    overall score, how many class pairs and classes are good, and the classes
    short of pixels. None when there was nothing to compare.

    analysis: result of luma_ge compute_silhouette_analysis()
    uploaded_classes, pixel_counts: as in build_summary()
    """
    per_class = analysis['per_class_df']
    if per_class.empty:
        return None

    names = {c['class_id']: c['class_name'] for c in uploaded_classes}
    matrix = analysis['pairwise_matrix']
    class_ids = list(matrix)
    pairs = [
        (matrix[a][b], a, b)
        for i, a in enumerate(class_ids) for b in class_ids[i + 1:]
    ]
    levels = [silhouette_label(score) for score, _a, _b in pairs]
    worst_score, worst_a, worst_b = min(pairs, key=lambda pair: pair[0])
    overall = round(float(analysis['overall_score']), 3)

    return {
        'overall': overall,
        'level': silhouette_label(overall),
        'mean_pairwise': round(sum(score for score, _a, _b in pairs) / len(pairs), 3),
        'min_pairwise': round(worst_score, 3),
        'worst_pair': '{} vs {}'.format(names.get(int(worst_a), worst_a), names.get(int(worst_b), worst_b)),
        'negative_sample_ratio': round(float(per_class['Negative_Ratio'].mean()), 3),
        'pair_counts': {
            'good': levels.count('good'),
            'weak': levels.count('med'),
            'poor': levels.count('poor'),
            'total': len(pairs),
        },
        'classes_good': int((per_class['Mean_Silhouette'] >= GOOD_SILHOUETTE).sum()),
        **_class_coverage(uploaded_classes, pixel_counts, {int(c) for c in class_ids}),
    }


def small_sample_pairs(analysis, uploaded_classes, pixel_counts, listed_pairs=()):
    """
    Class pairs TD cannot be trusted on, because a class has fewer than
    LOW_PIXEL_COUNT pixels, that the pairwise silhouette score rates below
    good; least separable first. With fewer pixels than bands TD gives a pair
    2.0 whatever its pixels are, so the sample quality card lists these pairs
    after TD's problem pairs.

    analysis: result of luma_ge compute_silhouette_analysis()
    uploaded_classes, pixel_counts: as in build_summary()
    listed_pairs: build_summary()'s 'problem_pairs'; a pair in it is left out
    """
    matrix = analysis['pairwise_matrix']
    names = {c['class_id']: c['class_name'] for c in uploaded_classes}
    listed = {frozenset((str(pair['Class1_ID']), str(pair['Class2_ID']))) for pair in listed_pairs}
    class_ids = list(matrix)

    pairs = []
    for i, a in enumerate(class_ids):
        for b in class_ids[i + 1:]:
            pixels_a, pixels_b = pixel_counts.get(int(a), 0), pixel_counts.get(int(b), 0)
            if min(pixels_a, pixels_b) >= LOW_PIXEL_COUNT:
                continue
            # A pair needs three pixels for a silhouette score; luma_ge gives 0.0 below that.
            if pixels_a + pixels_b < 3:
                continue
            score = round(float(matrix[a][b]), 3)
            if score >= GOOD_SILHOUETTE or frozenset((a, b)) in listed:
                continue
            pairs.append({
                'Class1_ID': a,
                'Class1_Name': names.get(int(a), a),
                'Class2_ID': b,
                'Class2_Name': names.get(int(b), b),
                'Silhouette_Score': score,
            })

    return sorted(pairs, key=lambda pair: pair['Silhouette_Score'])


def build_comparison(band_sets, silhouettes, td_summaries):
    """
    Before/after view of separability for the predictor step.

    band_sets: {'composite': [bands], 'with_predictors': [bands]}, before first
    silhouettes: {set key: build_silhouette(...) on that set's bands, or None}
    td_summaries: {set key: build_summary(...) on that set's bands, or None}

    TD is meant for the spectral bands alone (step 3) and can only rise when
    bands are added, so the silhouette score (computed on standardized
    features) is the one to show and compare once predictors are involved.
    """
    sets = [
        {
            'key': key,
            'bands': list(bands),
            'num_bands': len(bands),
            'td': td_summaries.get(key),
            'silhouette': silhouettes.get(key),
        }
        for key, bands in band_sets.items()
    ]

    change = None
    if len(sets) >= 2 and sets[0]['silhouette'] and sets[-1]['silhouette']:
        change = round(sets[-1]['silhouette']['overall'] - sets[0]['silhouette']['overall'], 3)

    return {'sets': sets, 'silhouette_change': change}
