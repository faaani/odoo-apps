# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import models


class ResGroups(models.Model):
    _inherit = 'res.groups'

    def unlink(self):
        # a rule without groups applies to everyone: a rule that loses its
        # last group is archived instead of silently widening
        Rule = self.env['field.group.rule']
        rules = Rule.sudo().with_context(active_test=False).search(
            [('group_ids', 'in', self.ids)])
        rules.filtered(lambda r: not (r.group_ids - self)).write({'active': False})
        res = super(ResGroups, self).unlink()
        Rule._clear_rules_cache()
        return res
