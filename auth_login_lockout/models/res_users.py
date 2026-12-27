# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models, tools, SUPERUSER_ID

from . import gate


class Users(models.Model):
    _inherit = 'res.users'

    @classmethod
    def _login(cls, db, credential, user_agent_env):
        # only a typed password can be guessed; passkeys and OAuth tokens
        # come with another type and go straight to core
        parent = super(Users, cls)._login
        login = (credential or {}).get('login')
        if (not isinstance(login, str) or not login.strip()
                or credential.get('type', 'password') != 'password'):
            return parent(db, credential, user_agent_env=user_agent_env)
        return gate.run(
            cls.pool, login,
            lambda: parent(db, credential, user_agent_env=user_agent_env),
            secret=credential.get('password'),
            interactive=(user_agent_env or {}).get('interactive', True))

    # XML-RPC / JSON-RPC calls send a user id and a password each time, so this
    # is a second way to guess passwords and it is counted the same way
    @classmethod
    def check(cls, db, uid, passwd):
        gate.refuse_rpc(cls.pool, uid, passwd)
        return cls._lockout_check(db, uid, passwd)

    # cached like the core method: only a password not seen yet is counted
    @classmethod
    @tools.ormcache('uid', 'passwd')
    def _lockout_check(cls, db, uid, passwd):
        parent = super(Users, cls).check
        with cls.pool.cursor() as cr:
            login = api.Environment(cr, SUPERUSER_ID, {})['res.users'].browse(uid).exists().login
        if not login or not passwd:
            return parent(db, uid, passwd)
        return gate.run(cls.pool, login, lambda: parent(db, uid, passwd),
                        uid=uid, secret=passwd, interactive=False)
