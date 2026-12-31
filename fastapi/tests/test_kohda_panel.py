"""Kohda chat panel routes: token hand-off, verification and the data route."""

import base64
import json
import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app import kohda_data
from app.routes.kohda_panel import PANEL_ID, PANEL_KEY

EMAIL = 'agent@linchpinglobal.net'


def test_token_requires_sign_in(client):
    assert client.get('/api/kohda-panel/token').status_code == 401


def test_token_round_trips_through_verify(client, make_user, auth_header):
    user = make_user(EMAIL, role='agent')

    response = client.get('/api/kohda-panel/token', headers=auth_header(EMAIL))

    assert response.status_code == 200
    token = response.json()['token']
    claims = jwt.decode(token, PANEL_KEY, algorithms=['HS256'], audience=PANEL_ID)
    assert claims['exp'] - claims['iat'] == 600
    verified = client.post('/api/kohda-panel/verify', json={'token': token})
    assert verified.status_code == 200
    assert verified.json() == {'sub': str(user.id), 'name': 'Test User', 'email': EMAIL, 'role': 'agent'}


def test_verify_refuses_bad_tokens(client):
    now = int(time.time())
    expired = jwt.encode({'sub': '1', 'aud': PANEL_ID, 'iat': now - 700, 'exp': now - 100}, PANEL_KEY, algorithm='HS256')
    other_app = jwt.encode({'sub': '1', 'aud': 'other', 'iat': now, 'exp': now + 600}, PANEL_KEY, algorithm='HS256')
    wrong_key = jwt.encode({'sub': '1', 'aud': PANEL_ID, 'iat': now, 'exp': now + 600}, 'nope', algorithm='HS256')
    for token in (expired, other_app, wrong_key, 'garbage'):
        assert client.post('/api/kohda-panel/verify', json={'token': token}).status_code == 401
    assert client.post('/api/kohda-panel/verify', json={}).status_code == 401


def test_data_refuses_unsigned_requests(client):
    response = client.post('/api/kohda-panel/data', json={'payload': '{}', 'signature': 'AAAA'})
    assert response.status_code == 401
    assert response.json()['ok'] is False


def _signed(private_key, **payload):
    text = json.dumps({'app': PANEL_ID, 'at': time.time(), 'id': uuid.uuid4().hex, **payload})
    return {'payload': text, 'signature': base64.b64encode(private_key.sign(text.encode())).decode()}


def test_data_reads_and_changes_in_one_transaction(client, make_user, monkeypatch):
    user = make_user(EMAIL, role='agent')
    private_key = Ed25519PrivateKey.generate()
    public = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    monkeypatch.setattr(kohda_data, 'KEY', base64.b64encode(public).decode())

    tables = client.post('/api/kohda-panel/data', json=_signed(private_key, op='tables'))
    assert tables.status_code == 200, tables.json()
    assert any(row[1] == 'users' for row in tables.json()['columns'])

    query = client.post('/api/kohda-panel/data', json=_signed(private_key, op='query', sql='select email, hashed_password from users'))
    assert query.status_code == 200
    assert query.json()['rows'][0][1] == '[hidden]'

    sql = f"update users set timezone = 'UTC' where id = {user.id}"
    preview = client.post('/api/kohda-panel/data', json=_signed(private_key, op='preview', sql=sql))
    assert preview.json()['count'] == 1
    check = client.post('/api/kohda-panel/data', json=_signed(private_key, op='query', sql='select timezone from users'))
    assert check.json()['rows'] == [[None]]  # the preview was rolled back

    change = client.post('/api/kohda-panel/data', json=_signed(private_key, op='change', sql=sql, rows=1))
    assert change.json() == {'ok': True, 'engine': 'sqlite', 'count': 1, 'changed': True}
    check = client.post('/api/kohda-panel/data', json=_signed(private_key, op='query', sql='select timezone from users'))
    assert check.json()['rows'] == [['UTC']]
