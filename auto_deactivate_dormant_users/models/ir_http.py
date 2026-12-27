# -*- coding: utf-8 -*-
# Part of auto_deactivate_dormant_users. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo import models

_logger = logging.getLogger(__name__)


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        result = super(IrHttp, self).session_info()
        user = self.env.user
        if user.share or getattr(self.env.cr, 'readonly', False):
            return result
        try:
            with self.env.cr.savepoint():
                user._dormancy_stamp_seen()
        except Exception:  # noqa: BLE001 - opening Odoo must never fail on this
            _logger.exception('Dormant users: could not note the activity of a user.')
        return result
