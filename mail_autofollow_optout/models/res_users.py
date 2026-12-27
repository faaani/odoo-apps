# -*- coding: utf-8 -*-
# Part of mail_autofollow_optout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    no_auto_follow = fields.Boolean(
        string='Do Not Follow Records Automatically',
        default=False,
        user_writeable=True,  # everyone sets their own
        help='When enabled, you are no longer subscribed automatically to '
             'records you create, comment on or get assigned. You can still '
             'follow anything manually with the Follow button.',
    )
