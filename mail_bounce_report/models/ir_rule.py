# -*- coding: utf-8 -*-
# Part of mail_bounce_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import models
from odoo.osv import expression


class IrRule(models.Model):
    _inherit = 'ir.rule'

    def _compute_domain(self, model_name, mode='read'):
        """Apply the user's record rules on contacts to the bounce report too.

        This covers rules added by other apps or by hand, which a fixed copy
        of the standard rules in this module would miss.
        """
        domain = super(IrRule, self)._compute_domain(model_name, mode)
        if model_name != 'mail.bounce.report':
            return domain
        partner_domain = self._compute_domain('res.partner', 'read')
        if not partner_domain:
            return domain
        through_partner = [
            ('partner_id.%s' % leaf[0], leaf[1], leaf[2])
            if isinstance(leaf, (list, tuple)) and isinstance(leaf[0], str) else leaf
            for leaf in partner_domain
        ]
        return expression.AND([domain or [], through_partner])
