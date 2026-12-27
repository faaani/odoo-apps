# -*- coding: utf-8 -*-
# Part of partner_private_address_type. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import fields, models


class BaseModuleUninstall(models.TransientModel):
    _inherit = 'base.module.uninstall'

    private_address_count = fields.Integer(compute='_compute_private_address_count')

    def _compute_private_address_count(self):
        """Addresses that uninstalling would show to every internal user."""
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        for wizard in self:
            names = wizard._get_modules().mapped('name')
            wizard.private_address_count = Partner.search_count(
                [('type', '=', 'private')]) if 'partner_private_address_type' in names else 0
