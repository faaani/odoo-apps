# -*- coding: utf-8 -*-
# Part of partner_bank_change_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models


class BasePartnerMergeAutomaticWizard(models.TransientModel):
    _inherit = 'base.partner.merge.automatic.wizard'

    @api.model
    def _update_foreign_keys(self, src_partners, dst_partner):
        """Merging contacts can move (or drop) bank accounts in plain SQL, up
        to Odoo 17, which no write() or unlink() ever sees."""
        bank_model = self.env['res.partner.bank']
        config = bank_model._bank_alert_config()
        accounts = bank_model.sudo().with_context(active_test=False).search(
            [('partner_id', 'in', src_partners.ids)]
        ) if config['enabled'] else bank_model
        before = accounts._bank_alert_snapshot()
        result = super(BasePartnerMergeAutomaticWizard,
                       self)._update_foreign_keys(src_partners, dst_partner)
        if before:
            if hasattr(accounts, 'invalidate_recordset'):
                accounts.invalidate_recordset()
            else:  # 14.0, 15.0
                accounts.invalidate_cache(ids=accounts.ids)
            bank_model._bank_alert_report(before, config['group'])
        return result
