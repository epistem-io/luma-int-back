import geopandas as gpd

from flask import current_app

from application import db
from application.models.luma import LulcClass, TrainingData
from application.utils.common import AppMessageException, ErrorCodeEnum

from shapely.geometry import shape, mapping
from geoalchemy2.shape import from_shape, to_shape


# map_index, throughout this module: which map's samples (see
# TrainingData.map_index). Where it defaults to None it means every map of
# the session; where it defaults to 1 it means the session's first (or only)
# map, which is all a Generate Map session has.

def get(known_session, map_index=None):
    query = TrainingData.query.filter_by(session_id=known_session.id)
    if map_index is not None:
        query = query.filter_by(map_index=map_index)
    return query.all()


def get_with_geometry(known_session, map_index=None):
    return TrainingData.get_by_session_id(known_session.id, to_json=True, map_index=map_index)


def process(known_session, input_data, map_index=1):
    """Replace one map's samples with input_data. The other map's are kept."""
    if type(input_data) != list:
        raise AppMessageException('invalid input: training data must be list', error=ErrorCodeEnum.ERR_VALIDATION)

    if len(input_data) == 0:
        raise AppMessageException('invalid input: training data must not be empty', error=ErrorCodeEnum.ERR_VALIDATION)

    reference_set, reference_dict_id, reference_dict_name = get_current_class_scheme(known_session)

    records = []
    for d in input_data:
        class_id = d.get('class_id')
        geom = d.get('geometry')

        if class_id is None or not geom:
            raise AppMessageException('invalid input: training data must contain class_id and geom', error=ErrorCodeEnum.ERR_VALIDATION)

        if class_id not in reference_dict_id:
            raise AppMessageException('invalid input: class_id not found in reference class', error=ErrorCodeEnum.ERR_VALIDATION)

        geom = shape(geom)

        records.append({
            'session_id': known_session.id,
            'map_index': map_index,
            'class_id': class_id,
            'class_name': reference_dict_id[class_id]['name'],
            'class_color': reference_dict_id[class_id]['color'],
            'geom': from_shape(geom, srid=4326)
        })

    delete(known_session, map_index=map_index)
    db.session.bulk_insert_mappings(TrainingData, records)
    db.session.commit()

    # return TrainingData.get_by_session_id(known_session.id, to_json=True)
    return [{
        'class_id': n['class_id'],
        'class_name': n['class_name'],
        'class_color': n['class_color'],
        'geometry': mapping(to_shape(n['geom'])),
        'session_id': n['session_id'],
        'map_index': n['map_index']
    } for n in records]

def process_file(known_session, aoi, filepath):
    current_app.logger.info('processing training data file: {}'.format(filepath))
    gdf = gpd.read_file(filepath)

    reference_set, reference_dict_id, reference_dict_name = get_current_class_scheme(known_session)

    target_field, confidence = find_lulc_column(gdf, reference_set)
    current_app.logger.info(f"Identified Column: {target_field} ({confidence:.1%} match rate)")

    if confidence < 1.0:
        raise AppMessageException('not all of the class is match with the reference class', error=ErrorCodeEnum.ERR_VALIDATION)

    # find_lulc_column leaves empty cells out of the match rate, so a 100% match
    # can still contain points without a class.
    empty_count = int(gdf[target_field].isna().sum())
    if empty_count:
        raise AppMessageException(
            f'{empty_count} of {len(gdf)} points have no value in the class column "{target_field}"',
            error=ErrorCodeEnum.ERR_VALIDATION
        )

    # No .prj in the zip: the coordinates cannot be placed on the map.
    if gdf.crs is None:
        raise AppMessageException(
            'the shapefile has no coordinate system: add its .prj file to the zip',
            error=ErrorCodeEnum.ERR_VALIDATION
        )

    # A row whose shape is null or empty has no location to sample.
    missing_geom_count = int((gdf.geometry.isna() | gdf.geometry.is_empty).sum())
    if missing_geom_count:
        raise AppMessageException(
            f'{missing_geom_count} of {len(gdf)} rows in the shapefile have no geometry',
            error=ErrorCodeEnum.ERR_VALIDATION
        )

    print(reference_dict_name)
    print(reference_dict_id)

    if gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)

    # Class ids as text, so "1" in a text column resolves like 1 in a number
    # column. find_lulc_column already compares ids this way.
    reference_dict_id_text = {str(class_id).lower(): reference for class_id, reference in reference_dict_id.items()}

    # Read the class column by label, not through itertuples(): itertuples()
    # renames any column that is not a plain Python identifier (`class`, `def`,
    # `_id`, `1kelas`, ...) to `_1`, `_2`, ..., so getattr(row, name) fails.
    records = []
    for value, geom in zip(gdf[target_field], gdf.geometry):
        class_name = None
        if isinstance(value, str):
            key = value.strip().lower()
            reference = reference_dict_name.get(key)
            if reference:
                class_name = value  # a class name is echoed as written in the file
            else:
                reference = reference_dict_id_text.get(key)
        else:
            reference = reference_dict_id.get(value)

        if reference is None:
            raise AppMessageException(
                f'class "{value}" in column "{target_field}" is not in the reference class',
                error=ErrorCodeEnum.ERR_VALIDATION
            )

        records.append({
            'session_id': known_session.id,
            'class_id': reference['id'],
            'class_name': class_name or reference['name'],
            'class_color': reference['color'],
            'geom': from_shape(geom, srid=4326)
        })

    return [{
        'class_id': n['class_id'],
        'class_name': n['class_name'],
        'class_color': n['class_color'],
        'geometry': mapping(to_shape(n['geom'])),
        'session_id': n['session_id']
    } for n in records]


def get_current_class_scheme(known_session):
    lulc_table = db.session.query(
        LulcClass.class_id,
        LulcClass.class_name,
        LulcClass.class_color,
    ).filter_by(session_id=known_session.id).distinct().all()

    reference_set = []
    reference_dict_id = {}
    reference_dict_name = {}
    for cls in lulc_table:
        reference_set.append(str(cls.class_id).lower())
        reference_set.append(cls.class_name.lower())
        reference_dict_id[cls.class_id] = {
            'id': cls.class_id,
            'name': cls.class_name,
            'color': cls.class_color
        }
        reference_dict_name[cls.class_name.lower()] = {
            'id': cls.class_id,
            'name': cls.class_name,
            'color': cls.class_color
        }

    return reference_set, reference_dict_id, reference_dict_name


def find_lulc_column(gdf, reference_set):
    best_col = None
    highest_match_rate = 0.0
    potential_cols = [c for c in gdf.columns if c not in ['geometry', 'index']]

    for col in potential_cols:
        unique_vals = gdf[col].dropna().unique().astype(str)

        if len(unique_vals) == 0:
            continue

        matches = sum(1 for v in unique_vals if v.strip().lower() in reference_set)
        match_rate = matches / len(unique_vals)

        if match_rate > highest_match_rate:
            highest_match_rate = match_rate
            best_col = col

        if highest_match_rate == 1.0:
            break

    return best_col, highest_match_rate


def delete(known_session, commit=False, map_index=None):
    query = TrainingData.query.filter_by(session_id=known_session.id)
    if map_index is not None:
        query = query.filter_by(map_index=map_index)
    query.delete()
    if commit:
        db.session.commit()


def set_default_training_points(known_session, map_indexes=(1,)):
    """
    Place the default scheme's reference points for each of the given maps.
    The reference points have no date, so both maps of an Identify Change
    session get the same ones.
    """
    query = '''
    insert into luma_training_data (
        session_id, map_index, class_id, class_name, class_color, 
        geom, created_date, modified_date
    )
    select
        :session_id session_id,
        :map_index map_index,
        classes.class_id,
        classes.class_name,
        classes.class_color,
        dt.geometry,
        current_timestamp created_date,
        current_timestamp modified_date
    from geos_aoi aoi
    left join data_training_indonesia_lulc dt on ST_Intersects(aoi.geom, dt.geometry)
    left join luma_lulc_class classes on classes.session_id = :session_id and classes.class_id = dt.kelas
    where aoi.session_id = :session_id and classes.class_id is not null
    '''

    for map_index in map_indexes:
        db.session.execute(db.text(query), {'session_id': known_session.id, 'map_index': map_index})
    db.session.commit()


def get_summary(known_session, map_index=1):
    query = (
        db.select(
            TrainingData.class_id,
            TrainingData.class_name,
            TrainingData.class_color,
            db.func.count().label("count"),
        )
        .where(TrainingData.session_id == known_session.id)
        .where(TrainingData.map_index == map_index)
        .group_by(
            TrainingData.class_id,
            TrainingData.class_name,
            TrainingData.class_color,
        )
        .order_by(TrainingData.class_id)
    )
    
    return [{
        'class_id': row.class_id,
        'class_name': row.class_name,
        'class_color': row.class_color,
        'total_items': row.count
    } for row in db.session.execute(query).all()]