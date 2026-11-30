"""
The Pub/Sub message that asks the worker for a report. It travels on the export
jobs' topic, where every other message is a bare export job id. Pure functions.
"""
import json

KIND = 'report'
LANGUAGES = ('id', 'en')


def encode(session_id, account_id, inputs=None, language=None):
    return json.dumps({
        'kind': KIND,
        'session_id': session_id,
        'account_id': account_id,
        'inputs': inputs or {},
        'language': language if language in LANGUAGES else LANGUAGES[0],
    })


def decode(data):
    """The request as a dict, or None when the message is not a report request."""
    try:
        message = json.loads(data)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.pop('kind', None) != KIND:
        return None
    return message
