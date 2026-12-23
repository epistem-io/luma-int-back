from application.models.luma import Luma
from application import db

from application.logic.luma.map_rules import row_map_index, save_mode
from application.utils.common import AppMessageException


def _find(known_session, map_index):
    # Oldest row first: two simultaneous first previews can have inserted
    # the same (session, map) twice; every reader must agree on one.
    return (
        Luma.query
        .filter_by(session_id=known_session.id, map_index=map_index)
        .order_by(Luma.created_date.asc())
        .first()
    )


def save_param(
    known_session,
    start_date:str,
    end_date:str,
    landsat_version:str = 'L8_SR',
    cloud_cover:int = 30,
    spatial_resolution:int = 30,
    map_index = None
):
    """
    Save the step-1 settings of a session.

    map_index None (Generate Map): create the row once and never change it,
    as before. map_index 1 or 2 (Identify Change): create that map's row, or
    update its period/satellite/cloud cover/resolution when it exists.
    """
    row_index = row_map_index(map_index)
    known_luma = _find(known_session, row_index)
    mode = save_mode(known_luma is not None, map_index)

    if mode == 'create':
        known_luma = Luma(
            session_id=known_session.id,
            map_index=row_index,
            start_date=start_date,
            end_date=end_date,
            landsat_version=landsat_version,
            cloud_cover=cloud_cover,
            spatial_resolution=spatial_resolution,
            ntrees=300,
            min_leaf=2,
            split_ratio=0.7,
            use_predictor=False
        )
        db.session.add(known_luma)
        db.session.commit()
    elif mode == 'update':
        known_luma.start_date = start_date
        known_luma.end_date = end_date
        known_luma.landsat_version = landsat_version
        known_luma.cloud_cover = cloud_cover
        known_luma.spatial_resolution = spatial_resolution
        db.session.commit()

    return known_luma


def get(known_session, validate=False, map_index=1):
    known_luma = _find(known_session, map_index)
    if not known_luma and validate:
        raise AppMessageException('luma params data (step-1) not found')
    return known_luma


def map_indexes(known_session):
    """The maps a session has step-1 settings for: [1], or [1, 2] for Identify Change."""
    rows = (
        db.session.query(Luma.map_index)
        .filter_by(session_id=known_session.id)
        .distinct()
        .all()
    )
    return sorted({row.map_index for row in rows}) or [1]
