# -*- coding: utf-8 -*-
# Part of database_neutralize_toggle. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import _, models
from odoo.exceptions import UserError

from .res_config_settings import PARAM_ACTIVE


class IrMailServer(models.Model):
    _inherit = 'ir.mail_server'

    def _connect__(self, *args, **kwargs):
        """No email leaves in Sandbox Mode.

        Without an active server Odoo uses the one of its configuration file,
        so archiving the servers is not enough.
        """
        if self.env['ir.config_parameter'].sudo().get_param(PARAM_ACTIVE) == '1':
            raise UserError(_(
                'Emails are blocked, because Sandbox Mode is on. An administrator '
                'can switch it off in the General Settings.'))
        return super(IrMailServer, self)._connect__(*args, **kwargs)
