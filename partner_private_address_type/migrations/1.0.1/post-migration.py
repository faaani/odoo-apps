# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """1.0.0 had a rule for all employees, which switched off other group rules
    on contacts. Its replacement was created just before this script."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('partner_private_address_type.rule_res_partner_private_restricted')
    for name in ('rule_res_partner_hide_private', 'rule_res_partner_see_private'):
        rule = env.ref('partner_private_address_type.%s' % name, raise_if_not_found=False)
        if rule:
            rule.unlink()
