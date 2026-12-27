# -*- coding: utf-8 -*-
# Part of activity_overdue_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import datetime, timedelta

import pytz

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged

SECRET = 'zebra.secret@example.com'
NAME_FIELDS = ['res_name', 'document_name', 'display_name']


@tagged('post_install', '-at_install')
class TestOverdueReport(TransactionCase):

    def setUp(self):
        super().setUp()
        self.employee = new_test_user(self.env, 'aor_employee', 'base.group_user')
        export = self.env.ref('base.group_allow_export', raise_if_not_found=False)
        if export:
            export.sudo().write({'users' if 'users' in export._fields else 'user_ids': [(4, self.employee.id)]})
        self.type = self.env['mail.activity.type'].create({'name': 'AOR test'})
        self.open_doc = self.env['res.partner'].create({'name': 'Open Partner'})
        # an employee has no access to the mail blacklist
        self.secret_doc = self.env['mail.blacklist'].create({'email': SECRET})
        self.Report = self.env['activity.overdue.report'].with_user(self.employee)
        self.domain = [('activity_type_id', '=', self.type.id)]

    def _activity(self, record, user, days=10, deadline=None):
        activity = self.env['mail.activity'].create({
            'res_model_id': self.env['ir.model']._get_id(record._name),
            'res_id': record.id,
            'activity_type_id': self.type.id,
            'date_deadline': deadline or datetime.utcnow().date() - timedelta(days=days),
        })
        # set in SQL: some series refuse to assign to a user without access
        activity.flush() if hasattr(activity, 'flush') and not hasattr(activity, 'flush_recordset') else activity.flush_recordset()
        self.env.cr.execute('UPDATE mail_activity SET user_id = %s WHERE id = %s', (user.id, activity.id))
        self.env['mail.activity'].invalidate_cache() if not hasattr(activity, 'invalidate_recordset') else activity.invalidate_recordset()
        return activity

    def _groups(self, field):
        try:
            with self.env.cr.savepoint():
                if hasattr(self.Report, 'formatted_read_group'):
                    return self.Report.formatted_read_group(self.domain, [field], ['__count'])
                return self.Report.read_group(self.domain, [field], [field], lazy=False)
        except Exception as error:  # grouping on this field may be refused
            return str(error)

    def test_name_of_unreadable_document_stays_hidden(self):
        row_id = self._activity(self.secret_doc, self.employee).id
        row = self.Report.search(self.domain)
        self.assertEqual(row.ids, [row_id], 'assigned to me: the row itself is listed')
        self.assertNotIn(SECRET, str(row.read(NAME_FIELDS)))
        self.assertNotIn(SECRET, str(self.Report.search_read(self.domain, NAME_FIELDS)))
        self.assertNotIn(SECRET, str(row.export_data(NAME_FIELDS)['datas']))
        self.assertFalse(row.document_ref)
        self.assertFalse(self.Report.search(self.domain + [('res_name', 'ilike', 'zebra')]))
        self.assertFalse(self.Report.search(self.domain + [('res_name', '=', SECRET)]))
        self.assertEqual(self.Report.search(self.domain + [('res_name', 'not ilike', 'zebra')]), row)
        self.assertFalse(self.Report.name_search('zebra'))
        for field in ('res_name', 'res_model_id', 'user_id'):
            self.assertNotIn(SECRET, str(self._groups(field)))
        # somebody who may read the document still finds it by name
        found = self.env['activity.overdue.report'].with_user(self.env.ref('base.user_admin')).search(
            self.domain + [('res_name', 'ilike', 'zebra')])
        self.assertEqual(found.ids, [row_id])
        self.assertEqual(found.res_name, SECRET)

    def test_rows_of_unreadable_documents_of_others(self):
        row = self.Report.browse(self._activity(self.secret_doc, self.env.ref('base.user_admin')).id)
        self.assertFalse(self.Report.search(self.domain))
        self.assertEqual(self.Report.search_count(self.domain), 0)
        self.assertFalse(self._groups('res_model_id'))
        with self.assertRaises(AccessError):
            row.read(NAME_FIELDS)
        with self.assertRaises(AccessError):
            row.export_data(NAME_FIELDS)
        if hasattr(row, 'web_read'):
            with self.assertRaises(AccessError):
                row.web_read({'summary': {}})

    def test_pages_are_counted_after_the_access_check(self):
        admin = self.env.ref('base.user_admin')
        for __ in range(3):
            self._activity(self.secret_doc, admin, days=30)
        mine = self._activity(self.open_doc, self.employee, days=1)
        order = 'date_deadline, id'
        self.assertEqual(self.Report.search(self.domain, limit=2, order=order).ids, [mine.id])
        self.assertEqual(self.Report.search(self.domain, offset=1, order=order).ids, [])
        self.assertEqual(self.Report.search_count(self.domain), 1)

    def test_days_overdue_in_the_assignees_time_zone(self):
        # 25 hours apart: at any moment at least one is not on the UTC date
        for zone in ('Pacific/Kiritimati', 'Pacific/Pago_Pago'):
            self.employee.tz = zone
            partner = self.employee.partner_id
            partner.flush_recordset() if hasattr(partner, 'flush_recordset') else partner.flush()
            today = datetime.now(pytz.timezone(zone)).date()
            row_id = self._activity(self.open_doc, self.employee, deadline=today - timedelta(days=1)).id
            row = self.Report.browse(row_id)
            self.assertEqual((row.urgency, row.days_overdue), ('overdue', 1), zone)

    def test_reading_a_list_with_a_model_i_cannot_access(self):
        self._activity(self.open_doc, self.employee, days=20)
        self._activity(self.secret_doc, self.employee, days=10)
        rows = self.Report.search(self.domain, order='date_deadline')
        data = rows.read(['document_ref', 'document_name'])
        self.assertIn('res.partner', str(data[0]['document_ref']))
        self.assertEqual(data[0]['document_name'], 'Open Partner')
        self.assertFalse(data[1]['document_ref'])
        self.assertNotIn(SECRET, data[1]['document_name'])

    def test_done_activity_leaves_the_report(self):
        activity = self._activity(self.open_doc, self.employee, days=10)
        row = self.Report.search(self.domain)
        self.assertEqual((row.days_overdue, row.res_name, row.document_name),
                         (10, 'Open Partner', 'Open Partner'))
        activity.action_done()
        self.assertFalse(self.Report.search(self.domain))
