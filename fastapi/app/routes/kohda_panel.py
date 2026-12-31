"""Kohda chat panel: sign-in hand-off and Kohda's data route.

GET  /api/kohda-panel/token   signed-in users get a short-lived token for the panel.
POST /api/kohda-panel/verify  Kohda's server checks such a token (no sign-in).
POST /api/kohda-panel/data    Kohda's signed data requests (checked in app/kohda_data.py).
"""
import hashlib
import sqlite3
import time

import jwt
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from ..auth import SECRET_KEY
from ..db import engine
from ..kohda_data import kohda_data
from ..models import User
from .auth import get_current_user

router = APIRouter()

PANEL_ID = 'pnl_XKRl98JIfIYuULrf'
TOKEN_SECONDS = 600
# Derived from the app's existing JWT secret, so no new setting is needed.
PANEL_KEY = hashlib.sha256(f'kohda-panel:{SECRET_KEY}'.encode('utf-8')).digest()


@router.get('/token')
def panel_token(current: User = Depends(get_current_user)):
    now = int(time.time())
    claims = {
        'sub': str(current.id),
        'name': current.full_name or ' '.join(filter(None, [current.first_name, current.last_name])) or current.email,
        'email': current.email,
        'role': (current.role or '').lower(),
        'aud': PANEL_ID,
        'iat': now,
        'exp': now + TOKEN_SECONDS,
    }
    return {'token': jwt.encode(claims, PANEL_KEY, algorithm='HS256')}


@router.post('/verify')
async def panel_verify(request: Request):
    try:
        body = await request.json()
        claims = jwt.decode(str(body['token']), PANEL_KEY, algorithms=['HS256'], audience=PANEL_ID,
                            options={'require': ['exp', 'aud', 'sub']})
    except Exception:
        return JSONResponse({'detail': 'Invalid token'}, status_code=401)
    return {key: claims.get(key) for key in ('sub', 'name', 'email', 'role')}


def _transaction(work):
    """One connection, one transaction: commit when work returns, roll back and re-raise when it raises."""
    if engine.dialect.name == 'sqlite':
        # A separate connection to the same file, for this request only, so the
        # app's own work never lands in Kohda's transaction.
        connection = sqlite3.connect(engine.url.database, isolation_level=None, timeout=5)
        try:
            connection.execute('pragma foreign_keys = on')
            connection.execute('begin')

            def run(sql, want):
                cursor = connection.execute(sql)
                if cursor.description is None:
                    return [], [], cursor.rowcount
                return [column[0] for column in cursor.description], [list(row) for row in cursor.fetchall()], cursor.rowcount

            try:
                work(run)
                connection.execute('commit')
            except Exception:
                if connection.in_transaction:
                    connection.execute('rollback')
                raise
        finally:
            connection.close()
        return

    with engine.begin() as conn:
        def run(sql, want):
            r = conn.execution_options(no_parameters=True).exec_driver_sql(sql)
            return (list(r.keys()), [list(x) for x in r.fetchall()], r.rowcount) if r.returns_rows else ([], [], r.rowcount)
        work(run)


@router.post('/data')
async def panel_data(request: Request):
    body = await request.body()
    status, answer = await run_in_threadpool(
        kohda_data, body, engine=engine.dialect.name, transaction=_transaction)
    return JSONResponse(answer, status_code=status)
