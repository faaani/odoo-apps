# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import models

from . import gate


class ResUsersTotp(models.Model):
    _inherit = 'res.users'

    def _totp_check(self, code):
        # Odoo 19 limits code guessing per user by itself, older series only
        # slow down one address at a time
        parent = super(ResUsersTotp, self)._totp_check
        return gate.run(self.pool, self.sudo().login, lambda: parent(code),
                        step='code', uid=self.id)
