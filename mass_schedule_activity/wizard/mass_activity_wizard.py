# -*- coding: utf-8 -*-
# Part of mass_schedule_activity. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class MassActivityWizard(models.TransientModel):
    _name = 'mass.activity.wizard'
    _description = 'Schedule Activities in Bulk'

    activity_type_id = fields.Many2one(
        'mail.activity.type', string='Activity Type', required=True,
        # 14.0 scopes activity types with res_model_id (m2o to ir.model);
        # the res_model Selection only exists from 15.0 on
        domain="['|', ('res_model_id', '=', False), ('res_model_id.model', '=', res_model)]")
    summary = fields.Char(string='Summary')
    note = fields.Html(string='Note')
    date_deadline = fields.Date(
        string='Due Date', required=True, default=fields.Date.context_today)
    user_id = fields.Many2one(
        'res.users', string='Assigned To', required=True,
        domain=[('share', '=', False)],
        default=lambda self: self.env.user)
    res_model = fields.Char(string='Model', readonly=True)
    record_count = fields.Integer(string='Records', readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super(MassActivityWizard, self).default_get(fields_list)
        model = self.env.context.get('active_model')
        ids = self.env.context.get('active_ids') or []
        if self.env.context.get('active_id') and not ids:
            ids = [self.env.context['active_id']]
        res.update(res_model=model, record_count=len(ids))
        return res

    def action_schedule(self):
        self.ensure_one()
        model = self.env.context.get('active_model')
        ids = self.env.context.get('active_ids') or []
        if not model or not ids:
            raise UserError(_('Select the records to schedule an activity on first.'))
        records = self.env[model].browse(ids).exists()
        if not records:
            raise UserError(_('The selected records no longer exist.'))
        if not hasattr(records, 'activity_schedule'):
            raise UserError(_('Activities cannot be scheduled on %s.') % model)
        if self.user_id.share:
            raise UserError(_('Activities can only be assigned to internal users.'))
        name = self.user_id.display_name
        # the assignee must be able to open the record to do the activity
        visible = self._readable_by(records, self.user_id)
        unreadable = records - visible
        done, refused = self._schedule_allowed(visible)
        skipped = []
        if unreadable:
            skipped.append(_('%(user)s has no access to %(records)s.') % {
                'user': name, 'records': self._record_names(unreadable)})
        if refused:
            skipped.append(_('You are not allowed to schedule activities on %s.') % self._record_names(refused))
        gone = len(set(ids)) - len(records)
        if gone:
            skipped.append(_('%s selected record(s) no longer exist.') % gone)
        if not done:
            raise UserError('\n'.join([_('No activity was scheduled.')] + skipped))
        message = _('%(count)s activity(ies) created for %(user)s.') % {
            'count': len(done), 'user': name}
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'title': _('Activities scheduled'),
                'message': ' '.join([message] + skipped),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _readable_by(self, records, user):
        """The part of ``records`` that ``user`` is allowed to open."""
        as_user = records.with_user(user).with_context(
            allowed_company_ids=user.company_ids.ids, active_test=False)
        try:
            allowed = set(as_user.search([('id', 'in', records.ids)]).ids)
        except AccessError:
            allowed = set()
        return records.filtered(lambda record: record.id in allowed)

    def _schedule_allowed(self, records):
        """Schedule on every record Odoo lets the current user schedule on.

        One refused record makes Odoo reject the whole batch, so a rejected
        batch is split in two until the refused records are found.
        Returns (scheduled records, refused records).
        """
        if not records:
            return records, records
        try:
            with self.env.cr.savepoint():
                records.activity_schedule(
                    act_type_xmlid=False,
                    date_deadline=self.date_deadline,
                    summary=self.summary or '',
                    note=self.note or False,
                    activity_type_id=self.activity_type_id.id,
                    user_id=self.user_id.id,
                )
        except AccessError:
            if len(records) == 1:
                return records.browse(), records
            half = len(records) // 2
            done_a, refused_a = self._schedule_allowed(records[:half])
            done_b, refused_b = self._schedule_allowed(records[half:])
            return done_a + done_b, refused_a + refused_b
        return records, records.browse()

    def _record_names(self, records):
        """A few names of ``records``, only those the current user may read."""
        names = [record.display_name for record in self._readable_by(records, self.env.user)[:5]]
        more = len(records) - len(names)
        if not names:
            return _('%s record(s)') % more
        if more:
            names.append(_('%s more') % more)
        return ', '.join(names)
