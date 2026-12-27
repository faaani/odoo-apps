# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models, tools

from . import gate


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _login(self, credential, user_agent_env):
        # only a typed password can be guessed; passkeys and OAuth tokens
        # come with another type and go straight to core
        login = (credential or {}).get('login')
        if (not isinstance(login, str) or not login.strip()
                or credential.get('type', 'password') != 'password'):
            return super()._login(credential, user_agent_env=user_agent_env)
        parent = super()._login
        return gate.run(
            self.pool, login,
            lambda: parent(credential, user_agent_env=user_agent_env),
            secret=credential.get('password'),
            interactive=(user_agent_env or {}).get('interactive', True))

    # XML-RPC / JSON-RPC calls send a user id and a password each time, so this
    # is a second way to guess passwords and it is counted the same way
    @api.model
    def _check_uid_passwd(self, uid, passwd):
        gate.refuse_rpc(self.pool, uid, passwd)
        return self._lockout_uid_passwd(uid, passwd)

    # cached like the core method: only a password not seen yet is counted
    @api.model
    @tools.ormcache('uid', 'passwd')
    def _lockout_uid_passwd(self, uid, passwd):
        parent = super()._check_uid_passwd
        login = self.sudo().browse(uid).exists().login
        if not login or not passwd:
            return parent(uid, passwd)
        return gate.run(self.pool, login, lambda: parent(uid, passwd),
                        uid=uid, secret=passwd, interactive=False)
