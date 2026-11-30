# tests/test_report_email.py
#
# Run with:  venv/Scripts/python -m unittest tests.test_report_email
#
# The report by email: the queue message, the email with the PDF, what the
# worker does with a request, and the route that queues it.

import email
import email.header
import os
import sys
import types
import unittest
from unittest import mock

from flask import Blueprint, Flask

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app_stubs import stubbed  # noqa: E402

COMMON = ['application.utils.common', 'application.utils.common.handler']
QUEUE = 'application.logic.luma.report.queue_message'
DELIVERY = 'application.logic.luma.report.delivery'
SERVICE = 'application.logic.luma.report.service'
MAIL = 'application.utils.mail'


def flask_app():
    app = Flask('test')
    app.config.update(ENV='development', MAIL_SMTP_HOST='smtp.test', MAIL_SMTP_PORT=587,
                      MAIL_SENDER='luma@test', MAIL_PASSWORD='x')
    return app


class FakeSmtp:
    """Stands in for smtplib.SMTP and keeps what was handed to the server."""
    sent = []
    fail = False

    def __init__(self, *_args):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, *_args):
        pass

    def sendmail(self, sender, recipients, text):
        if FakeSmtp.fail:
            raise OSError('smtp down')
        FakeSmtp.sent.append((recipients, email.message_from_string(text)))


def subject_of(message):
    return str(email.header.make_header(email.header.decode_header(message['Subject'])))


def html_of(message):
    part = next(p for p in message.walk() if p.get_content_type() == 'text/html')
    return part.get_payload(decode=True).decode('utf-8')


class Case(unittest.TestCase):
    def use_app_context(self, app=None):
        ctx = (app or flask_app()).app_context()
        ctx.push()
        self.addCleanup(ctx.pop)

    def use(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)


class QueueMessageTest(Case):
    def setUp(self):
        with stubbed([QUEUE]) as load:
            self.q = load(QUEUE)

    def test_a_request_survives_the_queue(self):
        data = self.q.encode('s-1', 'a-1', inputs={'aoi_method': 'upload'}, language='en')
        self.assertEqual(self.q.decode(data), {'session_id': 's-1', 'account_id': 'a-1',
                                               'inputs': {'aoi_method': 'upload'}, 'language': 'en'})

    def test_an_export_job_id_is_not_a_report_request(self):
        for job_id in ('b06e52c5-694d-4890-9a0e-ae9e4a581da5', '12345', ''):
            self.assertIsNone(self.q.decode(job_id))

    def test_other_json_is_not_a_report_request(self):
        self.assertIsNone(self.q.decode('{"kind": "something", "session_id": "s"}'))

    def test_unknown_language_becomes_indonesian(self):
        for language in (None, 'fr', 7, ['en']):
            self.assertEqual(self.q.decode(self.q.encode('s', 'a', language=language))['language'], 'id')


class SendEmailTest(Case):
    def setUp(self):
        FakeSmtp.sent, FakeSmtp.fail = [], False
        with stubbed([MAIL]) as load:
            self.mail = load(MAIL)
        self.use_app_context()
        self.use(mock.patch.object(self.mail.smtplib, 'SMTP', FakeSmtp))

    def test_attachment_arrives_byte_for_byte_with_its_name_and_type(self):
        content = bytes(range(256)) * 50
        self.mail.send_email('u@test', 'Hi', '<p>x</p>', attachments=[('Laporan.pdf', content, 'application/pdf')])
        recipients, message = FakeSmtp.sent[0]
        self.assertEqual(recipients, ['u@test'])
        part = next(p for p in message.walk() if p.get_filename())
        self.assertEqual(part.get_filename(), 'Laporan.pdf')
        self.assertEqual(part.get_content_type(), 'application/pdf')
        self.assertEqual(part.get_payload(decode=True), content)
        self.assertEqual(html_of(message), '<p>x</p>')

    def test_without_attachment_the_email_is_what_it_was(self):
        self.mail.send_email('u@test', 'Hi', '<p>x</p>')
        _recipients, message = FakeSmtp.sent[0]
        self.assertEqual(message.get_content_type(), 'multipart/alternative')
        self.assertEqual([p.get_content_type() for p in message.get_payload()], ['text/html'])


class DeliverTest(Case):
    REQUEST = {'session_id': 's-1', 'account_id': 'a-1', 'inputs': {'aoi_method': 'upload'}, 'language': 'id'}

    def setUp(self):
        FakeSmtp.sent, FakeSmtp.fail = [], False
        app = flask_app()
        app.logger.disabled = True
        self.use_app_context(app)
        with stubbed(COMMON + [MAIL, DELIVERY]) as load:
            mail = load(MAIL)
            self.delivery = load(DELIVERY)
        self.use(mock.patch.object(mail.smtplib, 'SMTP', FakeSmtp))
        self.account = types.SimpleNamespace(id='a-1', email='u@test', fullname='Ayu <b>')
        self.session = types.SimpleNamespace(id='s-1')
        self.delivery.Account.query.get.return_value = self.account
        self.delivery.Session.query.get.return_value = self.session
        self.delivery.service.build_report.return_value = (b'%PDF-1', 'application/pdf', 'Laporan_Luma.pdf')

    def test_the_pdf_is_emailed_to_the_account(self):
        self.delivery.deliver(self.REQUEST)
        self.assertEqual(len(FakeSmtp.sent), 1)
        recipients, message = FakeSmtp.sent[0]
        self.assertEqual(recipients, ['u@test'])
        part = next(p for p in message.walk() if p.get_filename())
        self.assertEqual((part.get_filename(), part.get_payload(decode=True)), ('Laporan_Luma.pdf', b'%PDF-1'))

    def test_the_report_is_built_for_the_requested_session_account_and_inputs(self):
        self.delivery.deliver(self.REQUEST)
        self.delivery.service.build_report.assert_called_once_with(
            self.session, self.account, inputs={'aoi_method': 'upload'})

    def test_the_email_follows_the_chosen_language(self):
        self.delivery.deliver(self.REQUEST)
        self.delivery.deliver(dict(self.REQUEST, language='en'))
        (_r1, indonesian), (_r2, english) = FakeSmtp.sent
        self.assertIn('siap', subject_of(indonesian))
        self.assertIn('ready', subject_of(english))
        self.assertIn('Halo', html_of(indonesian))
        self.assertIn('Hello', html_of(english))

    def test_the_email_has_no_unfilled_placeholders_and_escapes_the_name(self):
        self.delivery.deliver(self.REQUEST)
        html = html_of(FakeSmtp.sent[0][1])
        self.assertNotIn('{', html)
        self.assertIn('Ayu &lt;b&gt;', html)

    def test_a_failed_build_is_reported_to_the_user_without_an_attachment(self):
        self.delivery.service.build_report.side_effect = RuntimeError('secret internals')
        self.delivery.deliver(self.REQUEST)
        self.assertEqual(len(FakeSmtp.sent), 1)
        recipients, message = FakeSmtp.sent[0]
        self.assertEqual(recipients, ['u@test'])
        self.assertIn('belum dapat dibuat', subject_of(message))
        self.assertEqual([p for p in message.walk() if p.get_filename()], [])
        self.assertNotIn('secret internals', html_of(message))

    def test_a_mail_server_problem_does_not_escape(self):
        FakeSmtp.fail = True
        self.delivery.deliver(self.REQUEST)
        self.delivery.service.build_report.assert_called_once()
        self.assertEqual(FakeSmtp.sent, [])

    def test_a_deleted_account_is_skipped(self):
        self.delivery.Account.query.get.return_value = None
        self.delivery.deliver(self.REQUEST)
        self.delivery.service.build_report.assert_not_called()
        self.assertEqual(FakeSmtp.sent, [])

    def test_a_deleted_session_is_skipped(self):
        self.delivery.Session.query.get.return_value = None
        self.delivery.deliver(self.REQUEST)
        self.delivery.service.build_report.assert_not_called()
        self.assertEqual(FakeSmtp.sent, [])


class RequireSavedTest(Case):
    def setUp(self):
        self.use_app_context()
        with stubbed(COMMON + [SERVICE]) as load:
            self.service = load(SERVICE)
            self.error = load('application.utils.common').AppMessageException

    def saved(self, generation=True, image=True):
        self.service.store.get.return_value = types.SimpleNamespace(generation={'x': 1}) if generation else None
        self.service.export_job_logic.get_export_job.return_value = (
            types.SimpleNamespace(ee_image_serialized='{}') if image else None)

    def test_returns_the_saved_run(self):
        self.saved()
        row, job = self.service.require_saved('s-1')
        self.assertEqual((row.generation, job.ee_image_serialized), ({'x': 1}, '{}'))

    def test_refuses_when_there_is_no_map_yet(self):
        for generation, image in ((False, True), (True, False)):
            self.saved(generation, image)
            with self.assertRaises(self.error):
                self.service.require_saved('s-1')


class ReportRequestRouteTest(Case):
    ROUTES = 'application.apis.luma.routes'

    def setUp(self):
        app = flask_app()
        app.secret_key = 'x'
        self.use_app_context(app)
        blueprint = Blueprint('luma_apis', 'luma_apis')
        self.user = types.SimpleNamespace(id='a-1', email='u@test', is_authenticated=True)
        self.session = types.SimpleNamespace(id='s-1', account_id='a-1')
        with stubbed(COMMON + [QUEUE, self.ROUTES]) as load:
            load('application.apis.luma').luma_apis_blueprint = blueprint
            self.q = load(QUEUE)
            self.routes = load(self.ROUTES)
            self.service = load('application.logic.luma.report').service
            modules = {n: m for n, m in sys.modules.items() if n.startswith('application')}
        # the view imports the report service lazily, so the stubs stay importable for the request
        self.use(mock.patch.dict(sys.modules, {**modules, SERVICE: self.service}))
        self.use(mock.patch.object(self.routes, 'current_user', self.user))
        self.publish = mock.MagicMock()
        self.use(mock.patch.object(self.routes, 'publish', self.publish))
        self.routes.session_logic.get_session.return_value = self.session
        self.service.clean_inputs.side_effect = lambda inputs: inputs or {}
        self.error = self.routes.AppMessageException
        app.register_error_handler(self.error, lambda e: ({'error': str(e)}, 400))
        app.register_blueprint(blueprint, url_prefix='/luma')
        self.client = app.test_client()

    def post(self, **body):
        return self.client.post('/luma/report-request', json=dict({'session_id': 's-1'}, **body))

    def test_queues_the_request_and_names_the_address(self):
        response = self.post(language='en', inputs={'aoi_method': 'draw'})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json()['email'], 'u@test')
        (_topic, data), _kw = self.publish.call_args
        self.assertEqual(self.q.decode(data), {'session_id': 's-1', 'account_id': 'a-1',
                                               'inputs': {'aoi_method': 'draw'}, 'language': 'en'})

    def test_goes_to_the_topic_the_worker_listens_to(self):
        with mock.patch.dict(os.environ, {'PUBSUB_TOPIC_EXPORT': 'the-topic'}):
            self.post()
        self.assertEqual(self.publish.call_args[0][0], 'the-topic')

    def test_does_not_build_the_report_itself(self):
        self.assertEqual(self.post().status_code, 202)
        self.service.build_report.assert_not_called()

    def test_nothing_is_queued_without_a_map(self):
        self.service.require_saved.side_effect = self.error('no map')
        self.assertEqual(self.post().status_code, 400)
        self.publish.assert_not_called()

    def test_nothing_is_queued_for_someone_elses_map(self):
        self.session.account_id = 'someone-else'
        self.assertEqual(self.post().status_code, 400)
        self.publish.assert_not_called()

    def test_nothing_is_queued_when_logged_out(self):
        self.user.is_authenticated = False
        self.assertEqual(self.post().status_code, 400)
        self.publish.assert_not_called()

    def test_the_old_download_route_is_gone(self):
        self.assertEqual(self.client.post('/luma/report', json={'session_id': 's-1'}).status_code, 404)


class WorkerDispatchTest(Case):
    def setUp(self):
        with mock.patch('google.auth.default', return_value=(None, 'project')), \
                stubbed([QUEUE, 'worker_export'], prefixes=('application', 'luma_ge', 'worker_export')) as load:
            load('application').create_app.return_value = flask_app()
            self.q = load(QUEUE)
            self.worker = load('worker_export')
            self.delivery = load('application.logic.luma.report').delivery
            modules = {n: m for n, m in sys.modules.items() if n.startswith('application')}
        self.use(mock.patch.dict(sys.modules, {**modules, DELIVERY: self.delivery}))
        self.use(mock.patch('builtins.print'))

    def message(self, data):
        return types.SimpleNamespace(data=data.encode(), ack=mock.MagicMock())

    def test_a_report_request_is_delivered_then_acknowledged(self):
        message = self.message(self.q.encode('s-1', 'a-1', language='en'))
        self.worker.handle_message(message)
        self.delivery.deliver.assert_called_once_with(
            {'session_id': 's-1', 'account_id': 'a-1', 'inputs': {}, 'language': 'en'})
        self.worker.ExportJob.query.get.assert_not_called()
        message.ack.assert_called_once_with()

    def test_a_crash_while_delivering_is_acknowledged_not_retried_forever(self):
        self.delivery.deliver.side_effect = RuntimeError('db down')
        message = self.message(self.q.encode('s-1', 'a-1'))
        self.worker.handle_message(message)
        self.delivery.deliver.assert_called_once()
        message.ack.assert_called_once_with()

    def test_an_export_job_still_goes_to_the_export(self):
        self.worker.ExportJob.query.get.return_value = None
        message = self.message('b06e52c5-694d-4890-9a0e-ae9e4a581da5')
        self.worker.handle_message(message)
        self.worker.ExportJob.query.get.assert_called_once_with('b06e52c5-694d-4890-9a0e-ae9e4a581da5')
        self.delivery.deliver.assert_not_called()
        message.ack.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
