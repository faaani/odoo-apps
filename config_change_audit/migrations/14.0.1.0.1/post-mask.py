# -*- coding: utf-8 -*-
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    """Mask credentials that the previous version stored readable."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['config.change.audit']._config_audit_mask_stored()
