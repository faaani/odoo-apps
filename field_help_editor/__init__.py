# -*- coding: utf-8 -*-
# Part of field_help_editor. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo import SUPERUSER_ID, api
from . import models

_logger = logging.getLogger(__name__)


def uninstall_hook(cr, registry):
    """Give every customized field its original label and tooltip back."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for row in env['field.help.customization'].sudo().search([]):
        name = '%s.%s (%s)' % (row.model_name, row.field_name, row.lang)
        try:
            with env.cr.savepoint():
                row.action_reset()
        except Exception:
            _logger.warning("Could not restore the label of %s", name, exc_info=True)
