# -*- coding: utf-8 -*-
# Part of mail_autofollow_optout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models


class MailFollowers(models.Model):
    _inherit = 'mail.followers'

    # Odoo adds the creator and the assignee here directly, without going
    # through message_subscribe. The signature differs per series, but the
    # third argument is always partner_ids.
    @api.model
    def _insert_followers(self, res_model, res_ids, partner_ids, *args, **kwargs):
        context = self.env.context
        parents = context.get('mail_autofollow_parents')
        automatic = parents is not None or context.get('mail_autofollow_creating')
        if partner_ids and automatic and not context.get('mail_manual_subscribe'):
            partner_ids = self._autofollow_keep(partner_ids, parents or [])
        return super(MailFollowers, self)._insert_followers(res_model, res_ids, partner_ids, *args, **kwargs)

    def _autofollow_keep(self, partner_ids, parents):
        """Drop opted-out partners, except those who follow a parent record
        (e.g. the project of a task): they asked for its new records."""
        kept = self.env['mail.thread']._autofollow_optout_partners(partner_ids)
        opted_out = set(partner_ids) - set(kept)
        for res_model, res_id in parents:
            if not opted_out:
                break
            followed = self.sudo().search([
                ('res_model', '=', res_model),
                ('res_id', '=', res_id),
                ('partner_id', 'in', list(opted_out)),
            ]).mapped('partner_id').ids
            opted_out -= set(followed)
            kept = list(kept) + followed
        return kept
