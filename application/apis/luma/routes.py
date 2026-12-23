# application/apis/luma/routes.py
from application import db
from application.apis.luma import luma_apis_blueprint
from flask import make_response, request, jsonify, current_app, g as g_var
from flask import Response, stream_with_context
from flask_login import current_user
from flask_cors import cross_origin

import base64
import os
import uuid
import json
import arrow

# models


# logic
from application.logic.geos import aoi as aoi_logic
from application.logic.user import session as session_logic
from application.logic.luma import image_mosaic, lulc_classes, training_data, test, luma as luma_logic, lulc_map, predictor, separability, thematic, export_job as export_job_logic
from application.logic.luma import composite as composite_logic
from application.logic.luma.map_rules import parse_map_index, row_map_index
from application.logic.luma import predictor_optimizer
from application.logic.luma.gcs_export import write_author_metadata
from application.logic.luma.report import store as report_store
from application.logic.geos import gee_utils

# utils
from application.utils.common import AppMessageException, ErrorCodeEnum, ErrorStack
from application.utils.common import get_date, set_attr, get_default_list_param
from application.utils.common import app_exception_handler, success_handler
from application.utils.common import check_file, save_uploaded_file, remove_tree_file, upload_folder, process_zip
from application.utils.common import get_json


def _map_index_arg(raw):
    """A request's map number: 1, 2, or None when it was not sent."""
    try:
        return parse_map_index(raw)
    except ValueError as e:
        raise AppMessageException(str(e), error=ErrorCodeEnum.ERR_VALIDATION)


@luma_apis_blueprint.route('/image-mosaic', methods=['GET'])
@cross_origin()
def generate_image_mosaic():
    g_var.__api_name__ = 'generate_image_mosaic'
    g_var.__api_description__ = 'generate_image_mosaic'
    
    data = request.args
    session_id = data.get('session_id', '')
    start_date = data.get('start_date')
    end_date = data.get('end_date')
    landsat_version = data.get('landsat_version', 'L8_SR')
    cloud_cover = data.get('cloud_cover', 30)
    spatial_resolution = data.get('spatial_resolution', 30)

    # Identify Change sends 1 or 2; Generate Map sends nothing.
    try:
        map_index = parse_map_index(data.get('map_index'))
    except ValueError as e:
        raise AppMessageException(str(e), error=ErrorCodeEnum.ERR_VALIDATION)

    if not start_date:
        raise AppMessageException('please input: start date, format: yyyy-mm-dd', error=ErrorCodeEnum.ERR_VALIDATION)
    if not end_date:
        raise AppMessageException('please input: end date, format: yyyy-mm-dd', error=ErrorCodeEnum.ERR_VALIDATION)
    
    try:
        start_date = arrow.get(start_date).format('YYYY-MM-DD')
    except Exception as e:
        raise AppMessageException('invalid input: start date, format: yyyy-mm-dd', error=ErrorCodeEnum.ERR_VALIDATION)
    
    try:
        end_date = arrow.get(end_date).format('YYYY-MM-DD')
    except Exception as e:
        raise AppMessageException('invalid input: end date, format: yyyy-mm-dd', error=ErrorCodeEnum.ERR_VALIDATION)
    
    if cloud_cover:
        try:
            cloud_cover = int(cloud_cover)
        except Exception as e:
            raise AppMessageException('invalid input: cloud cover, format: positive number', error=ErrorCodeEnum.ERR_VALIDATION)
    
    if spatial_resolution:
        try:
            spatial_resolution = int(spatial_resolution)
        except Exception as e:
            raise AppMessageException('invalid input: spatial resolution, format: positive number, choices (10, 30, 100)', error=ErrorCodeEnum.ERR_VALIDATION)
        if spatial_resolution not in (10, 30, 100):
            raise AppMessageException('invalid input: spatial resolution, format: positive number, choices (10, 30, 100)', error=ErrorCodeEnum.ERR_VALIDATION)

    if landsat_version not in ('L1_RAW', 'L2_RAW', 'L3_RAW', 'L4_SR', 'L5_SR', 'L7_SR', 'L8_SR', 'L9_SR', 'S2_SR'):
        landsat_version = 'L8_SR'

    # Only Sentinel-2 has 10 m bands; Landsat is 30 m.
    if spatial_resolution == 10 and landsat_version != 'S2_SR':
        raise AppMessageException('invalid input: 10 m spatial resolution is only available for Sentinel-2', error=ErrorCodeEnum.ERR_VALIDATION)

    known_session = session_logic.get_session(session_id, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    # test.test_load_training_data(aoi)

    mosaic_results = image_mosaic.generate(session_id, aoi, start_date, end_date, landsat_version, cloud_cover, spatial_resolution)
    luma_logic.save_param(known_session, start_date, end_date, landsat_version, cloud_cover, spatial_resolution, map_index=map_index)

    results = {
        'message': 'success',
        'results': mosaic_results
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/image-mosaic/download-url', methods=['GET'])
@cross_origin()
def image_mosaic_download_url():
    """
    Lazily build the GeoTIFF download URL for the current session's mosaic
    (params saved by /image-mosaic). Called by the frontend on download click
    when /image-mosaic returned download_url = null (MOSAIC_FAST_PATH).
    Returns download_url = '' when Earth Engine refuses (e.g. > 50 MB request).
    """
    g_var.__api_name__ = 'image_mosaic_download_url'
    g_var.__api_description__ = 'image_mosaic_download_url'

    session_id = request.args.get('session_id', '')

    try:
        map_index = row_map_index(parse_map_index(request.args.get('map_index')))
    except ValueError as e:
        raise AppMessageException(str(e), error=ErrorCodeEnum.ERR_VALIDATION)

    known_session = session_logic.get_session(session_id, validate=True)
    known_luma = luma_logic.get(known_session, validate=True, map_index=map_index)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    start_date = arrow.get(known_luma.start_date).format('YYYY-MM-DD')
    end_date = arrow.get(known_luma.end_date).format('YYYY-MM-DD')
    landsat_version = known_luma.landsat_version or 'L8_SR'
    cloud_cover = known_luma.cloud_cover if known_luma.cloud_cover is not None else 30
    spatial_resolution = known_luma.spatial_resolution or 30

    composite = composite_logic.build_composite(aoi, start_date, end_date, landsat_version, cloud_cover)
    if composite is None:
        raise AppMessageException('no imagery found for the saved parameters', error=ErrorCodeEnum.ERR_NOT_FOUND)

    download_url = image_mosaic.get_download_url(
        composite, aoi, session_id, landsat_version, start_date, end_date, spatial_resolution
    )

    results = {
        'message': 'success',
        'results': { 'download_url': download_url }
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/lulc-classes', methods=['POST'])
@cross_origin()
def define_lulc_classes():
    g_var.__api_name__ = 'define_lulc_classes'
    g_var.__api_description__ = 'define_lulc_classes'
    
    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)
    
    data = request.get_json()

    session_id = data.get('session_id', '')
    classes = data.get('classes', [])
    
    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)

    classes = lulc_classes.process(known_session, classes, None, None)

    # The classes are shared by every map of the session, so new classes
    # clear every map's samples.
    map_indexes = luma_logic.map_indexes(known_session)
    training_data.delete(known_session, commit=True)
    if lulc_classes.is_default_scheme(classes):
        training_data.set_default_training_points(known_session, map_indexes)
    dt = training_data.get_with_geometry(known_session, map_index=1)

    results = {
        'message': 'success',
        'classes': classes,
        'training_data': dt,
        'training_data_summary': training_data.get_summary(known_session)
    }
    # Identify Change: map 2's samples, same shape as training_data.
    if 2 in map_indexes:
        results['training_data_2'] = training_data.get_with_geometry(known_session, map_index=2)

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/lulc-classes/upload', methods=['POST'])
@cross_origin()
def lulc_classes_upload():
    g_var.__api_name__ = 'lulc_classes_upload'
    g_var.__api_description__ = 'lulc_classes_upload'
    
    data = request.form

    session_id = data.get('session_id', '')
    file = request.files.get('file')

    extension = check_file(file, {'csv', 'xlsx', 'xls'})
    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)

    classes = lulc_classes.process(known_session, None, file, extension)
    
    results = {
        'message': 'success',
        'classes': classes
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/lulc-classes', methods=['DELETE'])
@cross_origin()
def lulc_classes_delete():
    g_var.__api_name__ = 'lulc_classes_delete'
    g_var.__api_description__ = 'lulc_classes_delete'
    
    session_id = request.args.get('session_id', '')
    known_session = session_logic.get_session(session_id, validate=True)

    lulc_classes.delete(known_session, commit=True)
    
    results = {
        'message': 'success',
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/training-data', methods=['POST'])
@cross_origin()
def training_data_post():
    g_var.__api_name__ = 'training_data_post'
    g_var.__api_description__ = 'training_data_post'
    
    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)
    
    data = request.get_json()
    
    session_id = data.get('session_id', '')
    input_data = data.get('training_data', [])
    # Identify Change sends 1 or 2; Generate Map sends nothing (map 1).
    map_index = row_map_index(_map_index_arg(data.get('map_index')))

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True, map_index=map_index)

    dt = training_data.process(known_session, input_data, map_index=map_index)
    
    results = {
        'message': 'success',
        'training_data': dt
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/training-data/upload', methods=['POST'])
@cross_origin()
def training_data_upload():
    g_var.__api_name__ = 'training_data_upload'
    g_var.__api_description__ = 'training_data_upload'
    
    data = request.form

    session_id = data.get('session_id', '')
    file = request.files.get('file')

    check_file(file, {'zip'})
    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)

    # Start from a clean slate too: leftovers from a crash (or from before the
    # cleanup below existed) must not be picked up by the extension scan.
    remove_tree_file(upload_folder, known_session.id)

    filepath = save_uploaded_file(session_id, file, skip_gcs=True)
    try:
        filepath = process_zip(filepath, session_id, get_extension='shp', skip_gcs=True)

        known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)
        dt = training_data.process_file(known_session, aoi, filepath)
    finally:
        # Always clean the session upload folder: a failed upload must not
        # leave a stale extracted .shp behind for the next attempt to pick up.
        remove_tree_file(upload_folder, known_session.id)

    results = {
        'message': 'success',
        'training_data': dt
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/training-data', methods=['DELETE'])
@cross_origin()
def training_data_delete():
    g_var.__api_name__ = 'training_data_delete'
    g_var.__api_description__ = 'training_data_delete'
    
    session_id = request.args.get('session_id', '')
    # With a map number only that map's samples go; without one, all of them.
    map_index = _map_index_arg(request.args.get('map_index'))
    known_session = session_logic.get_session(session_id, validate=True)

    training_data.delete(known_session, commit=True, map_index=map_index)
    
    results = {
        'message': 'success',
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/thematic-accuracy', methods=['POST'])
@cross_origin()
def thematic_accuracy_assessment():
    g_var.__api_name__ = 'thematic_accuracy_assessment'
    g_var.__api_description__ = 'thematic_accuracy_assessment'

    data = request.form

    session_id = data.get('session_id', '')
    file = request.files.get('file')

    check_file(file, {'zip'})
    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    # Same clean-slate rules as training-data upload: never let a stale
    # extracted .shp from a previous attempt leak into this one.
    remove_tree_file(upload_folder, known_session.id)

    filepath = save_uploaded_file(session_id, file, skip_gcs=True)
    try:
        filepath = process_zip(filepath, session_id, get_extension='shp', skip_gcs=True)

        validation_gdf = thematic.parse_validation_file(known_session, filepath)
        assessment = thematic.assess(known_session, aoi, luma, validation_gdf)
        try:
            report_store.save_thematic(session_id, assessment, file.filename)
        except Exception as e:
            db.session.rollback()
            current_app.logger.error('thematic accuracy: saving report data failed: {}'.format(e))
    finally:
        remove_tree_file(upload_folder, known_session.id)

    results = {
        'message': 'success',
        'thematic_accuracy': assessment,
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/predictor', methods=['POST'])
@cross_origin()
def post_predictor():
    g_var.__api_name__ = 'post_predictor'
    g_var.__api_description__ = 'post_predictor'
    
    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)
    
    data = request.get_json()

    session_id = data.get('session_id', '')
    min_leaf = data.get('min_leaf', 2)
    ntrees = data.get('ntrees', 300)
    predictors = data.get('predictors', [])

    if min_leaf:
        try:
            min_leaf = int(min_leaf)
        except Exception as e:
            raise AppMessageException('invalid input: min leaf, format: positive number', error=ErrorCodeEnum.ERR_VALIDATION)
        if min_leaf < 0:
            raise AppMessageException('invalid input: min leaf, format: positive number', error=ErrorCodeEnum.ERR_VALIDATION)

    if ntrees:
        try:
            ntrees = int(ntrees)
        except Exception as e:
            raise AppMessageException('invalid input: ntrees, format: positive number', error=ErrorCodeEnum.ERR_VALIDATION)
        if ntrees < 0:
            raise AppMessageException('invalid input: ntrees, format: positive number', error=ErrorCodeEnum.ERR_VALIDATION)

    split_ratio = data.get('split_ratio', 0.7)
    try:
        split_ratio = float(split_ratio)
    except Exception as e:
        raise AppMessageException('invalid input: split ratio, format: number between 0.1 and 0.9', error=ErrorCodeEnum.ERR_VALIDATION)
    if split_ratio > 1:
        # accept percent form (e.g. 70) as well as fraction (0.7)
        split_ratio = split_ratio / 100.0
    if split_ratio < 0.1 or split_ratio > 0.9:
        raise AppMessageException('invalid input: split ratio, format: number between 0.1 and 0.9', error=ErrorCodeEnum.ERR_VALIDATION)

    if predictors:
        try:
            predictors = list(predictors)
        except:
            raise AppMessageException('invalid input: predictor, format: list', error=ErrorCodeEnum.ERR_VALIDATION)

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)

    luma.ntrees = ntrees
    luma.min_leaf = min_leaf
    luma.split_ratio = split_ratio

    predictor.set_predictor_config(known_session, luma, predictors)

    return make_response(jsonify(success_handler({ 'message': 'success' })), 200)


@luma_apis_blueprint.route('/predictor/available', methods=['GET'])
@cross_origin()
def get_available_predictors():
    """
    Predictors for step 4, grouped, each flagged available or not for the
    sensor and period saved by /image-mosaic, plus the saved selection.
    A lookup in the engine's catalog: no Earth Engine request.
    """
    g_var.__api_name__ = 'get_available_predictors'
    g_var.__api_description__ = 'get_available_predictors'

    session_id = request.args.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)

    listing = predictor.list_available(luma)
    # last optimizer result, if any; 'stale' when its inputs changed since
    listing['recommendation'] = predictor_optimizer.saved_recommendation(known_session, luma)

    results = {
        'message': 'success',
        'results': listing,
    }

    return make_response(jsonify(success_handler(results)), 200)


def _predictors_arg():
    """?predictors=NDVI,ELEVATION (or the parameter repeated) -> list of ids."""
    ids = []
    for raw in request.args.getlist('predictors'):
        ids += [part.strip() for part in raw.split(',') if part.strip()]
    return ids


@luma_apis_blueprint.route('/predictor/preview', methods=['GET'])
@cross_origin()
def preview_predictors():
    """
    Tile layers for the predictors named in ?predictors=, each with a default
    colour scheme, for the map canvas. Predictors the engine could not
    produce for this area and period come back under 'skipped'.
    """
    g_var.__api_name__ = 'preview_predictors'
    g_var.__api_description__ = 'preview_predictors'

    session_id = request.args.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    ids = predictor.validated_ids(luma, _predictors_arg())
    if not ids:
        raise AppMessageException('please input: predictors', error=ErrorCodeEnum.ERR_VALIDATION)

    results = {
        'message': 'success',
        'results': predictor.preview(luma, aoi, ids),
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/predictor/download-url', methods=['GET'])
@cross_origin()
def predictor_download_url():
    """
    GeoTIFF download URL for the predictors named in ?predictors=, one band
    each. Returns download_url = '' when Earth Engine refuses (e.g. > 50 MB
    request), like /image-mosaic/download-url.
    """
    g_var.__api_name__ = 'predictor_download_url'
    g_var.__api_description__ = 'predictor_download_url'

    session_id = request.args.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    ids = predictor.validated_ids(luma, _predictors_arg())
    if not ids:
        raise AppMessageException('please input: predictors', error=ErrorCodeEnum.ERR_VALIDATION)

    results = {
        'message': 'success',
        'results': predictor.download_url(luma, aoi, session_id, ids),
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/predictor/optimize', methods=['GET'])
@cross_origin()
def optimize_predictors():
    """
    Run the predictor optimizer and stream its progress as NDJSON lines shaped
    like /lulc-map ({process, data, w, a, next}). The last line ('end')
    carries the recommendation, which is also saved on the session and
    returned by /predictor/available. A failure after the stream has started
    arrives as an 'error' line.

    ?predictors= narrows the candidates; default is every available predictor.
    """
    g_var.__api_name__ = 'optimize_predictors'
    g_var.__api_description__ = 'optimize_predictors'

    session_id = request.args.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    job = predictor_optimizer.prepare(known_session, luma, _predictors_arg())

    return Response(stream_with_context(predictor_optimizer.stream(job, aoi, luma)), mimetype='application/x-ndjson')


@luma_apis_blueprint.route('/input-summary', methods=['GET'])
@cross_origin()
def get_luma_summary():
    g_var.__api_name__ = 'get_luma_summary'
    g_var.__api_description__ = 'get_luma_summary'
    
    data = request.args
    session_id = data.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)
    
    luma = luma_logic.get(known_session, validate=True)

    train_data = training_data.get(known_session)
    if not train_data:
        lulc_classes.ensure_valid_classes(known_session)
        training_data.set_default_training_points(known_session)

    train_data_summary = training_data.get_summary(known_session)

    results = {
        'message': 'success',
        'data': {
            'luma_params': luma.to_json(),
            'training_data_summary': train_data_summary,
            'aoi': known_aoi.to_json()
        }
    }

    return make_response(jsonify(success_handler(results)), 200)


@luma_apis_blueprint.route('/lulc-map', methods=['GET'])
@cross_origin()
def generate_lulc_map():
    g_var.__api_name__ = 'generate_lulc_map'
    g_var.__api_description__ = 'generate_lulc_map'
    
    data = request.args
    session_id = data.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)
    
    luma = luma_logic.get(known_session, validate=True)

    train_data = training_data.get(known_session)
    if not train_data:
        lulc_classes.ensure_valid_classes(known_session)
        training_data.set_default_training_points(known_session)
    
    classes = lulc_classes.get(known_session)
    if not classes:
        raise AppMessageException('classes data (step-2) not found')
    
    # results = lulc_map.generate(known_session, known_aoi, aoi, luma, classes)

    # results = {
    #     'message': 'success',
    #     'results': results
    # }

    return Response(stream_with_context(lulc_map.generate(known_session, known_aoi, aoi, luma, classes)), mimetype='application/x-ndjson')


@luma_apis_blueprint.route('/download-request', methods=['POST'])
@cross_origin()
def download_request():
    g_var.__api_name__ = 'download_request'
    g_var.__api_description__ = 'download_request'

    if not current_user.is_authenticated:
        raise AppMessageException('unauthorized', error=ErrorCodeEnum.ERR_NOAUTH)

    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)

    data = request.get_json()
    session_id = data.get('session_id', '')

    known_session = session_logic.get_session(session_id, validate=True)

    if not known_session.account_id:
        known_session.account_id = current_user.id
        db.session.commit()
        
    job = export_job_logic.get_export_job(session_id)
    if not job or not job.ee_image_serialized:
        raise AppMessageException('no export job found, please run lulc-map first')

    user_email = current_user.email

    if job.status == 'done':
        author = current_user.fullname or user_email
        luma = luma_logic.get(known_session)
        start_date = luma.start_date.strftime('%Y-%m-%d')
        end_date = luma.end_date.strftime('%Y-%m-%d')
        filename = '{session_id}_LULC_{sensor}_{start_date}_{end_date}'.format(
            session_id=session_id,
            sensor=luma.landsat_version,
            start_date=start_date,
            end_date=end_date,
        )
        write_author_metadata(filename, author)
        export_job_logic.send_download_link(user_email, job.download_url, session_id)
        return make_response(jsonify(success_handler({'message': 'email sent', 'status': 'done'})), 200)

    export_job_logic.request_email(job.id, user_email)
    return make_response(jsonify(success_handler({'message': 'email will be sent when export completes', 'status': job.status})), 202)


@luma_apis_blueprint.route('/share-map', methods=['POST'])
@cross_origin()
def share_map():
    g_var.__api_name__ = 'share_map'
    g_var.__api_description__ = 'email the generated map result to a recipient'

    if not current_user.is_authenticated:
        raise AppMessageException('unauthorized', error=ErrorCodeEnum.ERR_NOAUTH)

    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)

    data = request.get_json()
    session_id = data.get('session_id', '')
    recipient_email = (data.get('recipient_email') or '').strip()
    recipient_name = (data.get('recipient_name') or '').strip()
    language = data.get('language') or 'id'

    if not recipient_email or not recipient_name:
        raise AppMessageException('invalid input: recipient_name and recipient_email are required', error=ErrorCodeEnum.ERR_VALIDATION)

    known_session = session_logic.get_session(session_id, validate=True)

    if not known_session.account_id:
        known_session.account_id = current_user.id
        db.session.commit()

    job = export_job_logic.get_export_job(session_id)
    if not job or not job.ee_image_serialized:
        raise AppMessageException('no export job found, please run lulc-map first')

    if job.status != 'done' or not job.download_url:
        raise AppMessageException('map export is not ready to be shared yet, please try again in a few minutes', error=ErrorCodeEnum.ERR_VALIDATION)

    sender_name = current_user.fullname or current_user.email
    export_job_logic.send_share_link(
        to_email=recipient_email,
        recipient_name=recipient_name,
        sender_name=sender_name,
        view_url=job.download_url,
        language=language,
    )

    return make_response(jsonify(success_handler({'message': 'email sent'})), 200)


@luma_apis_blueprint.route('/report', methods=['POST'])
@cross_origin()
def report():
    g_var.__api_name__ = 'report'
    g_var.__api_description__ = 'build the map report for download'

    if not current_user.is_authenticated:
        raise AppMessageException('unauthorized', error=ErrorCodeEnum.ERR_NOAUTH)

    if not request.is_json:
        raise AppMessageException('invalid input: request must be json', error=ErrorCodeEnum.ERR_VALIDATION)

    data = request.get_json()
    known_session = session_logic.get_session(data.get('session_id', ''), validate=True)

    if not known_session.account_id:
        known_session.account_id = current_user.id
        db.session.commit()
    elif known_session.account_id != current_user.id:
        raise AppMessageException('this map belongs to another account', error=ErrorCodeEnum.ERR_VALIDATION)

    # imported here so the app still starts where the report's package
    # (reportlab) is not installed yet
    from application.logic.luma.report import service as report_service

    content, mimetype, filename = report_service.build_report(known_session, current_user, inputs=data.get('inputs'))

    # Sent inside JSON rather than as a file response: download managers (IDM)
    # take over file responses and request them again without the login header,
    # so the user gets a login prompt instead of the report.
    return make_response(jsonify(success_handler({
        'filename': filename,
        'mimetype': mimetype,
        'content': base64.b64encode(content).decode('ascii'),
    })), 200)


@luma_apis_blueprint.route('/download-status', methods=['GET'])
@cross_origin()
def download_status():
    g_var.__api_name__ = 'download_status'
    g_var.__api_description__ = 'download_status'

    session_id = request.args.get('session_id', '')
    known_session = session_logic.get_session(session_id, validate=True)

    job = export_job_logic.get_export_job(session_id)
    if not job:
        raise AppMessageException('no export job found')

    return make_response(jsonify(success_handler({
        'job_id': job.id,
        'status': job.status,
        'download_url': job.download_url,
    })), 200)
    
@luma_apis_blueprint.route('/training-data/separability', methods=['GET'])
@cross_origin()
def training_data_separability():
    g_var.__api_name__ = 'training_data_separability'
    g_var.__api_description__ = 'training_data_separability'
    
    session_id = request.args.get('session_id', '')

    # Optional tuning (same bounds as LumaLite Module 4). Omitted -> defaults:
    # scale = session spatial resolution, max_pixels_per_class = 5000.
    def _optional_int(name, min_value, max_value):
        raw = request.args.get(name)
        if raw in (None, ''):
            return None
        try:
            value = int(float(raw))
        except Exception:
            raise AppMessageException(
                f'invalid input: {name}, format: integer between {min_value} and {max_value}',
                error=ErrorCodeEnum.ERR_VALIDATION,
            )
        if value < min_value or value > max_value:
            raise AppMessageException(
                f'invalid input: {name}, format: integer between {min_value} and {max_value}',
                error=ErrorCodeEnum.ERR_VALIDATION,
            )
        return value

    scale = _optional_int('scale', 10, 1000)
    max_pixels_per_class = _optional_int('max_pixels_per_class', 1000, 10000)

    # Identify Change scores each map on its own: that map's samples on that
    # map's composite. Generate Map sends nothing (map 1).
    map_index = row_map_index(_map_index_arg(request.args.get('map_index')))

    known_session = session_logic.get_session(session_id, validate=True)
    luma = luma_logic.get(known_session, validate=True, map_index=map_index)
    known_aoi, aoi = aoi_logic.get_ee_aoi(session_id)

    # With ?predictors= the analysis runs on the composite plus those
    # predictors and adds a before/after comparison (predictor step).
    predictor_ids = _predictors_arg()
    if predictor_ids:
        predictor_ids = predictor.validated_ids(luma, predictor_ids)
        outcome = separability.analyze_with_predictors(
            known_session,
            aoi,
            luma,
            predictor_ids,
            scale=scale,
            max_pixels_per_class=max_pixels_per_class,
        ) or {}

        results = {
            'message': 'success',
            'sample_quality': outcome.get('sample_quality'),
            'comparison': outcome.get('comparison'),
        }

        return make_response(jsonify(success_handler(results)), 200)

    sample_quality_result = separability.analyze(
        known_session,
        aoi,
        luma,
        scale=scale,
        max_pixels_per_class=max_pixels_per_class,
    )
    
    results = {
        'message': 'success',
        'sample_quality': sample_quality_result,
    }
    
    return make_response(jsonify(success_handler(results)), 200)