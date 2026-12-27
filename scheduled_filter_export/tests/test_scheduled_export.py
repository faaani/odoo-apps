# -*- coding: utf-8 -*-
# Part of scheduled_filter_export. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

# 2030-01-07 is a Monday
MONDAY = datetime(2030, 1, 7, 12, 0, 0)
TUESDAY = datetime(2030, 1, 8, 12, 0, 0)
WEDNESDAY = datetime(2030, 1, 9, 12, 0, 0)


@tagged('post_install', '-at_install')
class TestScheduledExport(TransactionCase):

    def setUp(self):
        super(TestScheduledExport, self).setUp()
        self.env['scheduled.export'].search([]).write({'enabled': False})
        self.company = self.env.company
        self.other = self.env['res.company'].create({'name': 'SFE Other Company'})
        self.user = new_test_user(self.env, 'sfe_user', 'base.group_user', tz='UTC')
        self.boss = new_test_user(
            self.env, 'sfe_boss', 'base.group_user,base.group_system', tz='UTC')
        self.boss.company_ids = self.company + self.other
        Partner = self.env['res.partner']
        self.parent = Partner.create({
            'name': 'SFE Parent', 'ref': 'SFE-REF', 'company_id': self.company.id})
        Partner.create({'name': 'SFE Own Child', 'parent_id': self.parent.id,
                        'company_id': self.company.id})
        self.parent_other = Partner.create({
            'name': 'SFE Hidden', 'ref': 'SFE-REF2', 'company_id': self.other.id})
        Partner.create({'name': 'SFE Hidden Child', 'parent_id': self.parent.id,
                        'company_id': self.other.id})

    def _export(self, name, fnames=('name',), model='res.partner', **vals):
        fields_ = self.env['ir.model.fields'].search([('model', '=', model)])
        by_name = {field.name: field.id for field in fields_}
        values = {
            'name': name,
            'model_id': self.env['ir.model'].search([('model', '=', model)]).id,
            'filter_domain': "[('name', '=like', 'SFE %')]",
            'run_as_user_id': self.user.id,
            'email_extra': 'out@example.com',
            'enabled': True,
            'line_ids': [(0, 0, {'field_id': by_name[fname], 'sequence': index})
                         for index, fname in enumerate(fnames)],
        }
        values.update(vals)
        return self.env['scheduled.export'].create(values)

    def _run(self, now=MONDAY):
        return self.env['scheduled.export']._cron_run_exports(now)

    def _mails(self, export):
        return self.env['mail.mail'].sudo().search(
            [('subject', '=', 'Scheduled export: %s' % export.name)])

    def _file(self, export):
        mail = self._mails(export).sorted('id')[-1]
        raw = mail.attachment_ids.sudo().raw
        # 20.0 wraps binary values
        return getattr(raw, 'content', raw).decode('utf-8-sig')

    def test_sent_once_to_current_recipients(self):
        gone = self.env['res.partner'].create(
            {'name': 'Left Us', 'email': 'gone@example.com'})
        export = self._export('once', recipient_ids=[(6, 0, gone.ids)])
        archived = self._export('archived', active=False)
        gone.active = False
        self.assertEqual(self._run(), export.ids)
        self.assertEqual(self._run(), [])
        self.assertEqual(len(self._mails(export)), 1)
        self.assertFalse(self._mails(archived))
        self.assertEqual(self._mails(export).email_to, 'out@example.com')

    def test_owner_rights_checked_at_every_run(self):
        self.user.company_ids = self.company + self.other
        rows = self._export('rows', ('name', 'ref'))
        crons = self._export('crons', model='ir.cron', filter_domain='[]',
                             run_as_user_id=self.boss.id)
        self.assertEqual(len(self._run()), 2)
        self.assertIn('SFE Hidden', self._file(rows))
        self.assertIn('SFE-REF', self._file(rows))
        # the owners lose a company, a field and a model
        self.user.company_ids = self.company
        self.patch(self.env['res.partner']._fields['ref'], 'groups', 'base.group_system')
        self.boss.write({'groups_id' if 'groups_id' in self.boss._fields else 'group_ids':
                         [(3, self.env.ref('base.group_system').id),
                          (3, self.env.ref('base.group_erp_manager').id)]})
        self.assertEqual(self._run(TUESDAY), rows.ids)
        self.assertIn('SFE Parent', self._file(rows))
        self.assertNotIn('SFE Hidden', self._file(rows))
        self.assertNotIn('SFE-REF', self._file(rows))
        # ... and the failing export did not stop the other one
        self.assertEqual(crons.last_run_state, 'error')
        self.assertEqual(len(self._mails(crons)), 1)
        # an archived owner sends nothing at all
        self.user.active = False
        self.assertEqual(self._run(WEDNESDAY), [])
        self.assertEqual(rows.last_run_state, 'error')
        self.assertEqual(len(self._mails(rows)), 2)

    def test_one_export_does_not_read_for_another(self):
        domain = "[('id', '=', %s)]" % self.parent.id
        boss = self._export('boss', ('name', 'child_ids'), sequence=1,
                            filter_domain=domain, run_as_user_id=self.boss.id)
        user = self._export('user', ('name', 'child_ids'), sequence=2,
                            filter_domain=domain)
        self.assertEqual(len(self._run()), 2)
        self.assertIn('SFE Hidden Child', self._file(boss))
        self.assertNotIn('SFE Hidden Child', self._file(user))
        self.assertIn('SFE Own Child', self._file(user))

    def test_failed_export_is_tried_the_next_day(self):
        weekly = self._export('weekly', interval_type='weekly', weekday='0')
        monthly = self._export('monthly', interval_type='monthly', day_of_month=7)
        broken = 'odoo.addons.scheduled_filter_export.models.scheduled_export.' \
                 'ScheduledExport._render_csv'
        with patch(broken, side_effect=ValueError('disk full')):
            self.assertEqual(self._run(), [])
            self.assertEqual(self._run(), [])
        self.assertEqual(weekly.last_run_state, 'error')
        self.assertFalse(self._mails(weekly))
        self.assertEqual(self._run(TUESDAY), [weekly.id, monthly.id])
        self.assertEqual(self._run(WEDNESDAY), [])
        self.assertEqual(len(self._mails(weekly)), 1)
        self.assertEqual(len(self._mails(monthly)), 1)

    def test_filter_like_the_filter_editor_writes_it(self):
        self.parent.user_id = self.user
        export = self._export('dynamic', filter_domain=(
            "[('user_id', '=', uid), "
            "('create_date', '>=', (context_today() - relativedelta(days=1))"
            ".strftime('%Y-%m-%d')), "
            "('create_date', '>=', datetime.datetime.combine(context_today() "
            "- datetime.timedelta(days=1), datetime.time(0, 0, 0)).to_utc()"
            ".strftime('%Y-%m-%d %H:%M:%S'))]"))
        self._run()
        self.assertEqual(self._file(export).split(), ['Name', 'SFE', 'Parent'])

    def test_text_cannot_become_a_formula(self):
        self.parent.name = "-2+3+cmd|' /C calc'!A0"
        export = self._export('formula', ('name', 'color'),
                              filter_domain="[('id', '=', %s)]" % self.parent.id)
        self.parent.color = -5
        self._run()
        line = self._file(export).splitlines()[1]
        self.assertTrue(line.startswith("'-2+3"), line)
        self.assertTrue(line.endswith(',-5'), line)

    def test_send_now(self):
        export = self._export('now', enabled=False)

        def fail(mails, *args, **kwargs):
            mails.write({'state': 'exception', 'failure_reason': 'no server'})
            return True

        with patch.object(self.env.registry['mail.mail'], 'send', fail):
            with self.assertRaises(UserError):
                export.action_run_now()
        # its creator may not send or preview it as somebody else
        manager = new_test_user(
            self.env, 'sfe_manager', 'base.group_user,base.group_erp_manager')
        export = self._export('foreign', enabled=False)
        self.env.cr.execute(
            'UPDATE scheduled_export SET create_uid = %s WHERE id = %s',
            (manager.id, export.id))
        export.invalidate_recordset() if hasattr(export, 'invalidate_recordset') \
            else export.invalidate_cache()
        for method in ('action_run_now', 'action_preview'):
            with self.assertRaises(AccessError):
                getattr(export.with_user(manager), method)()
        self.assertFalse(self._mails(export))
