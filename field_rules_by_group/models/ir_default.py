# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import _, api, models
from odoo.exceptions import AccessError


class IrDefault(models.Model):
    _inherit = 'ir.default'

    def _field_group_rules_check_default(self, fields):
        # a personal default would fill a read-only field on every new record
        for field in fields:
            if (field.model in self.env
                    and field.name in self.env[field.model]._field_group_rules_readonly()):
                raise AccessError(_(
                    'You cannot set a default for the field "%(field)s": it is '
                    'read-only for you (field rule).') % {'field': field.name})

    @api.model_create_multi
    def create(self, vals_list):
        self._field_group_rules_check_default(
            self.env['ir.model.fields'].sudo().browse(
                [v['field_id'] for v in vals_list if v.get('field_id')]))
        return super(IrDefault, self).create(vals_list)

    def write(self, vals):
        fields = self.sudo().mapped('field_id')
        if vals.get('field_id'):
            fields |= fields.browse(vals['field_id'])
        self._field_group_rules_check_default(fields)
        return super(IrDefault, self).write(vals)
