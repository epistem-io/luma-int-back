"""
Builds a requested report and emails it. Runs in the worker (worker_export.py),
because building takes too long to keep a browser waiting.
"""
import os
from html import escape

from flask import current_app

from application import db
from application.models.user import Account, Session
from application.utils.common import render_html_template
from application.utils.mail import send_email

from . import service

_TEMPLATE = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'utils', '_templates', 'report_email.html')

_READY_COPY = {
    'id': {
        'subject': '[Epistem] Laporan peta Luma Anda sudah siap',
        'header_subtitle': 'Laporan Peta Luma',
        'greeting': 'Halo {recipient},',
        'intro': 'Laporan peta Anda sudah selesai dibuat dan terlampir pada email ini dalam format PDF.',
        'detail': 'Nama berkas: {filename}',
        'footer_note': 'Anda menerima email ini karena meminta laporan peta di Luma.',
    },
    'en': {
        'subject': '[Epistem] Your Luma map report is ready',
        'header_subtitle': 'Luma Map Report',
        'greeting': 'Hello {recipient},',
        'intro': 'Your map report is finished and attached to this email as a PDF.',
        'detail': 'File name: {filename}',
        'footer_note': 'You received this email because you requested a map report in Luma.',
    },
}
_FAILED_COPY = {
    'id': {
        'subject': '[Epistem] Laporan peta Luma Anda belum dapat dibuat',
        'header_subtitle': 'Laporan Peta Luma',
        'greeting': 'Halo {recipient},',
        'intro': 'Maaf, terjadi kendala saat membuat laporan peta Anda, sehingga laporannya belum dapat kami kirimkan.',
        'detail': 'Silakan minta kembali laporan tersebut dari Luma. Jika kendala berlanjut, hubungi kami dengan '
                  'menyertakan ID Sesi: {session_id}',
        'footer_note': 'Anda menerima email ini karena meminta laporan peta di Luma.',
    },
    'en': {
        'subject': '[Epistem] Your Luma map report could not be made',
        'header_subtitle': 'Luma Map Report',
        'greeting': 'Hello {recipient},',
        'intro': 'Sorry, something went wrong while we were making your map report, so we could not send it.',
        'detail': 'Please request the report again from Luma. If it keeps happening, contact us and include this '
                  'session ID: {session_id}',
        'footer_note': 'You received this email because you requested a map report in Luma.',
    },
}


def _send(account, copy, attachments=None, **details):
    details = {key: escape(str(value)) for key, value in details.items()}
    body = render_html_template(
        _TEMPLATE,
        header_subtitle=copy['header_subtitle'],
        greeting=copy['greeting'].format(recipient=escape(account.fullname or account.email)),
        intro=copy['intro'],
        detail=copy['detail'].format(**details),
        footer_note=copy['footer_note'],
    )
    send_email(account.email, copy['subject'], body, attachments=attachments)


def deliver(request):
    """
    request: a decoded queue_message. Emails the report, or a note that it could
    not be made. The user has been told an email is coming, so neither a failed
    build nor a failing mail server may stop the worker.
    """
    session_id, language = request['session_id'], request['language']
    account = Account.query.get(request['account_id'])
    session = Session.query.get(session_id)
    if not account or not session:
        current_app.logger.warning('report: session {} or its account is gone, skipping'.format(session_id))
        return

    try:
        content, mimetype, filename = service.build_report(session, account, inputs=request['inputs'])
    except Exception as e:
        current_app.logger.error('report: building for session {} failed: {}'.format(session_id, e))
        db.session.rollback()
        copy, attachments, details = _FAILED_COPY[language], None, {'session_id': session_id}
    else:
        copy, attachments, details = _READY_COPY[language], [(filename, content, mimetype)], {'filename': filename}

    try:
        _send(account, copy, attachments=attachments, **details)
    except Exception as e:
        current_app.logger.error('report: emailing session {} failed: {}'.format(session_id, e))
