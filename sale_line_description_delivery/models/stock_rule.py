# -*- coding: utf-8 -*-
# Part of sale_line_description_delivery. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import models


class StockRule(models.Model):
    _inherit = 'stock.rule'

    def _get_custom_move_fields(self):
        # copies values['sld_description'] (set by the sale line, or by the
        # previous move of the chain) onto the new stock move
        fields = super(StockRule, self)._get_custom_move_fields()
        fields.append('sld_description')
        return fields

    def _get_stock_move_values(self, product_id, *args):
        move_values = super(StockRule, self)._get_stock_move_values(product_id, *args)
        text = args[-1].get('sld_description')  # the last argument is "values"
        if text:
            partner = self.env['res.partner'].browse(move_values.get('partner_id'))
            product = product_id.with_context(lang=partner.lang or self.env.lang)
            move_values['description_picking'] = self.env['stock.move']._sld_compose(
                product, self.picking_type_id, text)
        return move_values

    def _push_prepare_move_copy_values(self, move_to_copy, *args):
        # the next step needs its own instructions, not those of the step before
        # (and Odoo 18 would replace the whole text with the product's)
        values = super(StockRule, self)._push_prepare_move_copy_values(move_to_copy, *args)
        if move_to_copy.sld_description:
            product = move_to_copy.product_id.with_context(
                lang=move_to_copy.partner_id.lang or self.env.lang)
            values['description_picking'] = move_to_copy._sld_compose(
                product, self.picking_type_id, move_to_copy.sld_description)
        return values
