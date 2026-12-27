# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models, tools, SUPERUSER_ID

from . import gate


class Users(models.Model):
    _inherit = 'res.users'

    @classmethod
    def _login(cls, db, login, password, user_agent_env):
        parent = super(Users, cls)._login
        if not isinstance(login, str) or not login.strip() or not password:
            return parent(db, login, password, user_agent_env=user_agent_env)
        return gate.run(
            cls.pool, login,
            lambda: parent(db, login, password, user_agent_env=user_agent_env),
            secret=password,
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
