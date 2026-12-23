# application/models/geos/aoi.py
from venv import create
from application import db
from application.utils.common import get_date, map_attr, get_uuid

from geoalchemy2 import Geometry
import json

from sqlalchemy.dialects.postgresql import JSONB

class Luma(db.Model):
    __tablename__ = 'luma_general'
    id = db.Column(db.String(36), primary_key=True, default=get_uuid)
    
    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma')

    # 1 = the session's only map (Generate Map) or the earlier period
    # (Identify Change); 2 = the later period (Identify Change only).
    map_index = db.Column(db.Integer, nullable=False, default=1, server_default='1')

    start_date = db.Column(db.DateTime, nullable=True)
    end_date = db.Column(db.DateTime, nullable=True)
    landsat_version = db.Column(db.String(10), nullable=True)
    cloud_cover = db.Column(db.Integer, nullable=True)
    spatial_resolution = db.Column(db.Integer, nullable=True)
    ntrees = db.Column(db.Integer, nullable=True)
    min_leaf = db.Column(db.Integer, nullable=True)
    split_ratio = db.Column(db.Float, nullable=True)  # training fraction 0-1; NULL = legacy 0.7
    predictor_config = db.Column(JSONB, nullable=True)
    use_predictor = db.Column(db.Boolean, default=False)
    predictor_recommendation = db.Column(JSONB, nullable=True)  # last predictor optimizer result; NULL = not run
    
    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)
    
    def to_json(self, attr=[]):
        if attr:
            return map_attr(self, attr)
        
        return {
            'id': self.id,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'landsat_version': self.landsat_version,
            'cloud_cover': self.cloud_cover,
            'spatial_resolution': self.spatial_resolution,
            'ntrees': self.ntrees,
            'min_leaf': self.min_leaf,
            'split_ratio': self.split_ratio,
            'predictor_config': self.predictor_config,
            'use_predictor': self.use_predictor,
            'session_id': self.session_id,
            'map_index': self.map_index,

            'created_date': self.created_date.isoformat() if self.created_date else None,
            'modified_date': self.modified_date.isoformat() if self.modified_date else None,
        }


class Layers(db.Model):
    __tablename__ = 'luma_layers'
    id = db.Column(db.String(36), primary_key=True, default=get_uuid)
    
    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma_layers')

    name = db.Column(db.String(256), nullable=True)
    code = db.Column(db.String(20), nullable=True, index=True)
    url = db.Column(db.String(256), nullable=True)

    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)

    def to_json(self, attr=[]):
        return {
            'id': self.id,
            'session_id': self.session_id,

            'name': self.name,
            'code': self.code,
            'url': self.url,

            'created_date': self.created_date.isoformat() if self.created_date else None,
            'modified_date': self.modified_date.isoformat() if self.modified_date else None,
        }


class LulcClass(db.Model):
    __tablename__ = 'luma_lulc_class'
    id = db.Column(db.String(36), primary_key=True, default=get_uuid)
    
    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma_lulc_class')

    class_id = db.Column(db.Integer, nullable=True)
    class_name = db.Column(db.String(256), nullable=True)
    class_color = db.Column(db.String(20), nullable=True)

    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)

    def to_json(self, attr=[]):
        return {
            'id': self.id,
            'session_id': self.session_id,

            'class_id': self.class_id,
            'class_name': self.class_name,
            'class_color': self.class_color,

            'created_date': self.created_date.isoformat() if self.created_date else None,
            'modified_date': self.modified_date.isoformat() if self.modified_date else None,
        }


class TrainingData(db.Model):
    __tablename__ = 'luma_training_data'
    id = db.Column(db.Integer, primary_key=True)

    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma_training_data')

    # The map these samples belong to, same numbering as Luma.map_index:
    # 1 = the session's only map (Generate Map) or the earlier period
    # (Identify Change); 2 = the later period (Identify Change only).
    map_index = db.Column(db.Integer, nullable=False, default=1, server_default='1')

    class_id = db.Column(db.Integer, nullable=True)
    class_name = db.Column(db.String(256), nullable=True)
    class_color = db.Column(db.String(20), nullable=True)
    geom = db.Column(Geometry(geometry_type='GEOMETRY', srid=4326))

    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)

    def to_json(self, attr=[]):
        return {
            'id': self.id,
            'session_id': self.session_id,
            'map_index': self.map_index,

            'class_id': self.class_id,
            'class_name': self.class_name,
            'class_color': self.class_color,

            'created_date': self.created_date.isoformat() if self.created_date else None,
            'modified_date': self.modified_date.isoformat() if self.modified_date else None,
        }
    
    @staticmethod
    def get_by_session_id(session_id, to_json=False, map_index=None):
        """A session's samples; map_index None = every map's."""
        filters = {'session_id': session_id}
        if map_index is not None:
            filters['map_index'] = map_index

        dt = db.session.query(
            TrainingData.session_id,
            TrainingData.map_index,
            TrainingData.class_id,
            TrainingData.class_name,
            TrainingData.class_color,
            TrainingData.created_date,
            TrainingData.modified_date,
            db.func.ST_AsGeoJSON(TrainingData.geom).label("geom")
        ).filter_by(**filters).all()

        if to_json:
            return [
                {
                    **row._asdict(),
                    "geom": json.loads(row.geom) if row.geom else None,
                    "created_date": row.created_date.isoformat() if row.created_date else None,
                    "modified_date": row.modified_date.isoformat() if row.modified_date else None,
                }
                for row in dt
            ]

        return dt


class ExportJob(db.Model):
    __tablename__ = 'luma_export_job'
    id = db.Column(db.String(36), primary_key=True, default=get_uuid)

    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma_export_job')

    status = db.Column(db.String(20), default='ready')  # ready | pending | done | failed
    download_url = db.Column(db.Text, nullable=True)
    ee_image_serialized = db.Column(JSONB, nullable=True)
    email_requested = db.Column(db.Boolean, default=False)
    requester_email = db.Column(db.String(255), nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)


class ReportData(db.Model):
    """What the map report needs from a run; one row per session (see logic/luma/report/store.py)."""
    __tablename__ = 'luma_report_data'
    id = db.Column(db.String(36), primary_key=True, default=get_uuid)

    session_id = db.Column(db.String(36), db.ForeignKey('user_session.id'), index=True, nullable=False)
    session = db.relationship('Session', backref='luma_report_data')

    generation = db.Column(JSONB, nullable=True)  # snapshot written when the map is generated
    thematic = db.Column(JSONB, nullable=True)    # latest thematic accuracy test; cleared on regeneration

    created_date = db.Column(db.DateTime, default=get_date)
    modified_date = db.Column(db.DateTime, default=get_date, onupdate=get_date)