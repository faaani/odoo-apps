# -*- coding: utf-8 -*-
# Part of sale_line_description_delivery. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    # the text of the sale line, kept so that every step of the delivery gets it
    sld_description = fields.Text(readonly=True)

    @api.model
    def _sld_compose(self, product, picking_type, text):
        """The product's own instructions for this operation, then the text."""
        if hasattr(product, '_get_picking_description'):  # 19.0 and later
            own = product._get_picking_description(picking_type)
        else:
            own = product._get_description(picking_type)
        own = (own or '').strip()
        if own in ('', (product.name or '').strip(), (product.display_name or '').strip(), text):
            return text
        return own + '\n' + text

    def _prepare_procurement_values(self):
        values = super(StockMove, self)._prepare_procurement_values()
        if self.sld_description:
            values['sld_description'] = self.sld_description
        return values

    @api.model_create_multi
    def create(self, vals_list):
        # components of a kit: 19.0 and later name them after the kit instead
        for vals in vals_list:
            text = vals.get('sld_description')
            manual = vals.get('description_picking_manual')
            if (text and manual and vals.get('bom_line_id')
                    and vals.get('description_picking', manual) != manual):
                picking_type = self.env['stock.picking.type'].browse(vals.get('picking_type_id'))
                vals['description_picking'] = self._sld_compose(
                    self.env['product.product'].browse(vals['product_id']), picking_type, text)
        return super(StockMove, self).create(vals_list)
