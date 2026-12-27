# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
"""The one place where a password (or two-factor code) check is let through.

Each attempt is written down *before* the secret is checked, so requests sent in
parallel cannot all slip past the counter. Everything runs on cursors opened
here: a failed login rolls the request transaction back, which would otherwise
take the evidence with it. That is why these cursors are committed by hand.
"""
import logging
import time
from contextlib import contextmanager

import psycopg2
from psycopg2.pool import PoolError

from odoo import api, SUPERUSER_ID
from odoo.exceptions import AccessDenied
from odoo.http import request

_logger = logging.getLogger(__name__)

# first key of the PostgreSQL advisory lock, the second one is the login
LOCK_SPACE = 7316001
# how long a request waits for other checks of the same login to finish
PENDING_WAIT = 10.0
# the database is busy (a flood of requests can cause this on purpose): wait,
# then refuse, never let a password through uncounted
BUSY = (PoolError, psycopg2.OperationalError)


def _insist(func):
    deadline = time.time() + PENDING_WAIT
    while True:
        try:
            return func()
        except BUSY:
            if time.time() >= deadline:
                raise
        time.sleep(0.1)


def remote_ip():
    """Source address of the current request, or '' outside a request."""
    try:
        if request:
            return request.httprequest.environ.get('REMOTE_ADDR') or ''
    except Exception:  # pragma: no cover - never let telemetry break a login
        pass
    return ''


@contextmanager
def _env(pool):
    with pool.cursor() as cr:
        yield api.Environment(cr, SUPERUSER_ID, {})


def _commit(env):
    env['auth.login.attempt']._flush_attempts()
    env.cr.commit()  # pylint: disable=invalid-commit


@contextmanager
def _one_at_a_time(env, login):
    """Serialise the bookkeeping (never the password check) per login.

    A session lock followed by a commit, so that the statements inside see what
    the previous holder of the lock has committed.
    """
    cr = env.cr
    cr.execute('SELECT pg_advisory_lock(%s, hashtext(%s))', (LOCK_SPACE, login))
    _commit(env)
    try:
        yield
        _commit(env)
    except Exception:
        cr.rollback()
        raise
    finally:
        cr.execute('SELECT pg_advisory_unlock(%s, hashtext(%s))', (LOCK_SPACE, login))
        _commit(env)


def _uid_of(env, login):
    """The account that core would check this login against, or False."""
    users = env['res.users']
    return users.search(users._get_login_domain(login),
                        order=users._get_login_order(), limit=1).id


def _is_machine_secret(env, uid, secret, interactive):
    """True for credentials nobody can guess: an OAuth token, or an API key
    used by a program. A lockout must not stop those."""
    if not uid or not isinstance(secret, str) or not secret:
        return False
    user = env['res.users'].browse(uid)
    if 'oauth_access_token' in user._fields and user.oauth_access_token == secret:
        return True
    return not interactive and env['res.users.apikeys']._check_credentials(
        scope='rpc', key=secret) == uid


def _enter(pool, login, ip, step, uid, secret, interactive):
    """Reserve one attempt. None: refused. {}: nothing to count."""
    with _env(pool) as env:
        attempts = env['auth.login.attempt']
        key = attempts._normalize_login(login)
        if not attempts._lockout_config()['enabled'] or not key:
            return {}
        uid = uid or _uid_of(env, login)
        if step == 'password' and _is_machine_secret(env, uid, secret, interactive):
            attempts._record_attempt(key, ip, 'success')
            _commit(env)
            return {}
        deadline = time.time() + PENDING_WAIT
        while True:
            with _one_at_a_time(env, key):
                known = attempts._is_known(key, ip, uid, step)
                locked_until = attempts._locked_until(key, ip, uid, step)
                busy = not locked_until and attempts._is_full(key, ip, known, step)
                if not locked_until and not busy:
                    row = attempts._record_attempt(
                        key, ip, 'pending', step=step, known=known, user_ref=uid)
                    return {'id': row.id, 'key': key, 'ip': ip, 'uid': uid,
                            'step': step, 'known': known}
                if locked_until or time.time() >= deadline:
                    attempts._record_blocked(key, ip, known, step)
                    _logger.info(
                        'auth_login_lockout: refused login for %r from %s, locked until %s UTC',
                        key, ip or 'unknown', locked_until or 'the running checks end')
                    return None
            time.sleep(0.1)


def _passed(pool, state):
    with _env(pool) as env:
        with _one_at_a_time(env, state['key']):
            env['auth.login.attempt']._attempt_passed(state['id'])


def _failed(pool, state):
    key, ip, step = state['key'], state['ip'], state['step']
    with _env(pool) as env:
        attempts = env['auth.login.attempt']
        with _one_at_a_time(env, key):
            before = attempts._locked_until(key, ip, state['uid'], step)
            attempts.browse(state['id']).exists().write({'result': 'failed'})
            attempts._flush_attempts()
            # true for exactly one failure, so the alert is sent once
            locked_until = not before and attempts._locked_until(key, ip, state['uid'], step)
        if locked_until:
            _logger.warning(
                'auth_login_lockout: login %r locked out until %s UTC after '
                'repeated failures (last attempt from %s)',
                key, locked_until, ip or 'unknown')
            attempts._notify_lockout(key, ip, locked_until, state['known'], step)
            _commit(env)


def _drop(pool, state):
    with _env(pool) as env:
        env['auth.login.attempt'].browse(state['id']).exists().unlink()
        _commit(env)


def _quietly(func, pool, state):
    try:
        _insist(lambda: func(pool, state))
    except Exception:
        _logger.exception('auth_login_lockout: could not record a login attempt')


def run(pool, login, check, step='password', uid=None, secret=None, interactive=True):
    """Call ``check`` (the standard verification) unless the login is locked."""
    ip = remote_ip()
    try:
        state = _insist(lambda: _enter(pool, login, ip, step, uid, secret, interactive))
    except BUSY:
        _logger.warning('auth_login_lockout: database busy, login refused', exc_info=True)
        state = None
    except Exception:
        # a bug in the throttling must never make the database
        # unloggable-into: fall through to standard authentication
        _logger.exception('auth_login_lockout: lockout check failed, allowing the attempt through')
        state = {}
    if state is None:
        # the plain "access denied" of a wrong password: telling the visitor
        # about the lockout would hand an attacker the policy for free
        raise AccessDenied()
    if not state:
        return check()
    try:
        result = check()
    except AccessDenied:
        _quietly(_failed, pool, state)
        raise
    except Exception:
        _quietly(_drop, pool, state)
        raise
    _quietly(_passed, pool, state)
    return result


def _rpc_locked(pool, uid, passwd, ip):
    with _env(pool) as env:
        user = env['res.users'].browse(uid).exists()
        attempts = env['auth.login.attempt']
        if not (user and passwd and attempts._locked_until(user.login, ip, uid)
                and not _is_machine_secret(env, uid, passwd, False)):
            return False
        key = attempts._normalize_login(user.login)
        attempts._record_blocked(key, ip, attempts._is_known(key, ip, uid), 'password')
        _commit(env)
        return True


def refuse_rpc(pool, uid, passwd):
    """Raise for a locked account on every RPC call, cached password or not."""
    ip = remote_ip()
    try:
        refused = _insist(lambda: _rpc_locked(pool, uid, passwd, ip))
    except BUSY:
        _logger.warning('auth_login_lockout: database busy, call refused', exc_info=True)
        refused = True
    except Exception:
        _logger.exception('auth_login_lockout: lockout check failed, allowing the call through')
        refused = False
    if refused:
        raise AccessDenied()
