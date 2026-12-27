# -*- coding: utf-8 -*-
# Part of followers_bulk_manage. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class FollowersBulkWizard(models.TransientModel):
    _name = 'followers.bulk.wizard'
    _description = 'Manage Followers in Bulk'

    partner_add_ids = fields.Many2many(
        'res.partner', 'followers_bulk_wizard_add_rel', 'wizard_id', 'partner_id',
        string='Followers to Add')
    partner_remove_ids = fields.Many2many(
        'res.partner', 'followers_bulk_wizard_remove_rel', 'wizard_id', 'partner_id',
        string='Followers to Remove')
    subtype_ids = fields.Many2many(
        'mail.message.subtype', 'followers_bulk_wizard_subtype_rel', 'wizard_id',
        'subtype_id', string='Subscribe To',
        domain="['|', ('res_model', '=', False), ('res_model', '=', res_model)]",
        help='Leave empty to use the default subscription subtypes of the model. '
             'Applies to the followers being added.')
    res_model = fields.Char(string='Model', readonly=True)
    record_count = fields.Integer(string='Records', readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super(FollowersBulkWizard, self).default_get(fields_list)
        res.update(res_model=self.env.context.get('active_model'),
                   record_count=len(self._context_record_ids()))
        return res

    def _context_record_ids(self):
        """Selected ids, tolerating the single-record (active_id) binding."""
        ids = self.env.context.get('active_ids') or []
        if not ids and self.env.context.get('active_id'):
            ids = [self.env.context['active_id']]
        return list(ids)

    def _selected_records(self):
        """Resolve the selection and refuse anything we cannot legitimately touch."""
        model = self.env.context.get('active_model')
        ids = self._context_record_ids()
        if not model or not ids:
            raise UserError(_('Select the records whose followers you want to manage first.'))
        records = self.env[model].browse(ids).exists()
        if not records:
            raise UserError(_('The selected records no longer exist.'))
        if 'message_follower_ids' not in records._fields:
            raise UserError(_('Followers cannot be managed on %s.') % model)
        return records

    def _writable_records(self, records):
        """Changing someone's subscription counts as a write on the record: keep
        only the records the user may write, so one refused record does not stop
        the others. No sudo() here - the user's own access rights decide."""
        if hasattr(records, '_filtered_access'):    # 18.0+
            return records._filtered_access('write')
        if not records.check_access_rights('write', raise_exception=False):
            return records.browse()
        return records._filter_access_rules('write')

    def _subscribe(self, records, partner_ids):
        if not self.subtype_ids:
            # Odoo itself leaves existing followers alone here
            records.message_subscribe(partner_ids=partner_ids)
            return
        # With explicit subtypes message_subscribe *replaces* the subscription of
        # existing followers: pass it only the records not followed yet.
        for partner_id in partner_ids:
            followed = self.env['mail.followers'].search([
                ('res_model', '=', records._name),
                ('res_id', 'in', records.ids),
                ('partner_id', '=', partner_id),
            ]).mapped('res_id')
            records.browse(set(records.ids) - set(followed)).message_subscribe(
                partner_ids=[partner_id], subtype_ids=self.subtype_ids.ids)

    def _follower_count(self, model, res_ids, partner_ids):
        if not partner_ids:
            return 0
        return self.env['mail.followers'].search_count([
            ('res_model', '=', model),
            ('res_id', 'in', res_ids),
            ('partner_id', 'in', partner_ids),
        ])

    def action_apply(self):
        self.ensure_one()
        add_ids = self.partner_add_ids.ids
        remove_ids = self.partner_remove_ids.ids
        if not add_ids and not remove_ids:
            raise UserError(_('Choose at least one follower to add or to remove.'))
        overlap = self.partner_add_ids & self.partner_remove_ids
        if overlap:
            raise UserError(
                _('%s cannot be added and removed at the same time.')
                % ', '.join(overlap.mapped('display_name')))

        selected = self._selected_records()
        records = self._writable_records(selected)
        if not records:
            raise UserError(_('You are not allowed to change any of the selected records.'))
        skipped = len(selected) - len(records)
        model = records._name
        res_ids = records.ids

        removed = 0
        if remove_ids:
            removed = self._follower_count(model, res_ids, remove_ids)
            # KEYWORD arguments only: on 14.0 the second positional of
            # message_(un)subscribe is channel_ids, not subtype_ids.
            records.message_unsubscribe(partner_ids=remove_ids)

        added = 0
        if add_ids:
            before = self._follower_count(model, res_ids, add_ids)
            self._subscribe(records, add_ids)
            added = self._follower_count(model, res_ids, add_ids) - before

        message = _(
            '%(added)s follower(s) added and %(removed)s removed '
            'across %(records)s record(s).'
        ) % {'added': added, 'removed': removed, 'records': len(records)}
        if skipped:
            message += ' ' + _(
                '%s record(s) skipped because you may not change them.') % skipped

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'title': _('Followers updated'),
                'message': message,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
