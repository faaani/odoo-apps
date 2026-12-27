# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import _, api, models
from odoo.exceptions import AccessError


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    # a file field (an image, for example) is stored as an attachment, which
    # can be written directly instead of through the record

    def _field_group_rules_check_file(self, pairs):
        for model, field in pairs:
            if (field and model in self.env
                    and field in self.env[model]._field_group_rules_readonly()):
                raise AccessError(_(
                    'The field "%(field)s" is read-only for you (field rule).'
                ) % {'field': field})

    def _field_group_rules_files(self):
        if self.env.su:
            return []
        return [(a.res_model, a.res_field) for a in self.sudo()]

    @api.model_create_multi
    def create(self, vals_list):
        context = self.env.context
        self._field_group_rules_check_file(
            (v.get('res_model', context.get('default_res_model')),
             v.get('res_field', context.get('default_res_field')))
            for v in vals_list)
        return super(IrAttachment, self).create(vals_list)

    def write(self, vals):
        old = self._field_group_rules_files()
        self._field_group_rules_check_file(old + [
            (vals.get('res_model', model), vals.get('res_field', field))
            for model, field in (old or [(None, None)])])
        return super(IrAttachment, self).write(vals)

    def unlink(self):
        self._field_group_rules_check_file(self._field_group_rules_files())
        return super(IrAttachment, self).unlink()
