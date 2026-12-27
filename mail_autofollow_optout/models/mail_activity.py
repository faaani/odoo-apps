# -*- coding: utf-8 -*-
# Part of mail_autofollow_optout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models


class MailActivity(models.Model):
    _inherit = 'mail.activity'

    # An activity subscribes its assignee. When that is yourself it looks like
    # a click on Follow, so say that it is automatic.
    @api.model_create_multi
    def create(self, vals_list):
        activities = super(
            MailActivity, self.with_context(mail_autofollow_assigning=True)
        ).create(vals_list)
        return activities.with_env(self.env)

    def write(self, vals):
        return super(
            MailActivity, self.with_context(mail_autofollow_assigning=True)
        ).write(vals)
