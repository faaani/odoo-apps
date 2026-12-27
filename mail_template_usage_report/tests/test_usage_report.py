# -*- coding: utf-8 -*-
import contextlib
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestUsageReport(TransactionCase):

    def setUp(self):
        super(TestUsageReport, self).setUp()
        self.Report = self.env['mail.template.usage.report']
        self.partner = self.env['res.partner'].create(
            {'name': 'Sara', 'email': 'sara@najd.example'})

    def _flush(self):
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:  # 14.0 and 15.0
            self.env['base'].flush()

    def _template(self, name):
        return self.env['mail.template'].create({
            'name': name,
            'model_id': self.env.ref('base.model_res_partner').id,
            'subject': name,
            'body_html': '<p>Hello</p>',
        })

    def _line(self, template):
        self._flush()
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:  # 14.0 and 15.0
            self.env.cache.invalidate()
        return self.Report.search([('template_id', '=', template.id)])

    def _assert_used(self, template, where):
        line = self._line(template)
        self.assertTrue(line.in_use, where)
        self.assertTrue(line.referenced, where)
        self.assertFalse(line.never_used, where)
        self.assertEqual(line.usage_status, 'configured', where)
        self.assertIn(where, line.used_by)
        self.assertNotIn(line, self.Report.search([('in_use', '=', False)]))

    def _manual_field(self, name, **values):
        if hasattr(self.registry, 'reset_changes'):
            self.addCleanup(self.registry.reset_changes)
        else:  # 20.0: rebuild the models once the field is rolled back
            self.addCleanup(self.registry._setup_models__, self.env.cr, [])
        return self.env['ir.model.fields'].create(dict(
            values, name=name, field_description=name, state='manual',
            model_id=self.env.ref('base.model_res_partner').id,
            ttype='many2one', relation='mail.template'))

    def test_sends_counted_after_commit_without_locking_template(self):
        template = self._template('Welcome')
        self.assertEqual(self._line(template).usage_status, 'never')
        self.assertTrue(self._line(template).never_used)
        template.send_mail(self.partner.id)
        Composer = self.env['mail.compose.message']
        if 'res_ids' in Composer._fields:  # 17.0 and later
            target = {'default_res_ids': self.partner.ids}
        else:
            target = {'default_res_id': self.partner.id}
        composer = Composer.with_context(
            default_composition_mode='comment', default_model='res.partner',
            **target).create({'template_id': template.id})
        if hasattr(composer, '_action_send_mail'):
            composer._action_send_mail()
        else:  # 14.0
            composer.send_mail()
        self._flush()
        # nothing may update the template row inside the sending transaction
        self.env.cr.execute(
            'SELECT mtur_send_count FROM mail_template WHERE id = %s', (template.id,))
        self.assertFalse(self.env.cr.fetchone()[0])
        # run what Odoo runs after the commit, on the test's cursor
        with patch.object(type(self.registry), 'cursor',
                          lambda *a, **k: contextlib.nullcontext(self.env.cr)):
            self.env.cr.postcommit.run()
        line = self._line(template)
        self.assertEqual(line.send_count, 2)
        self.assertEqual(line.usage_status, 'recent')
        self.assertTrue(line.in_use)

    def test_server_action_and_activity_type(self):
        by_action, by_code, by_activity, unused = [
            self._template(n) for n in ('Action', 'Code', 'Activity', 'Unused')]
        model = self.env.ref('base.model_res_partner').id
        self.env['ir.actions.server'].create({
            'name': 'Mail them', 'model_id': model, 'state': 'mail_post',
            'template_id': by_action.id})
        self.env['ir.model.data'].create({
            'module': '__custom__', 'name': 'mtur_code_template',
            'model': 'mail.template', 'res_id': by_code.id})
        self.env['ir.actions.server'].create({
            'name': 'Mail by code', 'model_id': model, 'state': 'code',
            'code': "env.ref('__custom__.mtur_code_template').send_mail(1)"})
        self.env['mail.activity.type'].create({
            'name': 'Follow up', 'mail_template_ids': [(6, 0, by_activity.ids)]})
        self._assert_used(by_action, 'Server Action')
        self.assertEqual(self._line(by_action).reference_count, 1)
        self._assert_used(by_code, 'Server Action Code')
        self._assert_used(by_activity, 'Activity Type')
        self.assertFalse(self._line(unused).in_use)

    def test_settings_and_default_values(self):
        by_setting, by_default = self._template('Invoice'), self._template('Default')
        # the parameter the Sales settings write, without needing Sales here
        params = self.env['ir.config_parameter']
        key = 'sale.default_invoice_email_template'
        if hasattr(params, 'set_str'):  # 20.0
            params.set_str(key, str(by_setting.id))
        else:
            params.set_param(key, str(by_setting.id))
        field = self.env.ref('mail.field_mail_compose_message__template_id')
        self.env['ir.default'].create(
            {'field_id': field.id, 'json_value': str(by_default.id)})
        self._assert_used(by_setting, 'System Parameter')
        self._assert_used(by_default, 'Default Value')

    def test_record_field_added_after_install(self):
        """A stage, a company setting, a website: any field of any app."""
        template = self._template('Stage')
        self._manual_field('x_stage_template_id')
        self.partner.x_stage_template_id = template
        self._flush()
        self.Report._register_hook()
        self._assert_used(template, 'Contact')

    def test_company_dependent_field(self):
        template = self._template('Per company')
        if 'ir.property' in self.env:  # up to 17.0
            field = self._manual_field('x_company_template_id')
            self.env['ir.property'].create({
                'name': field.name, 'fields_id': field.id, 'type': 'many2one',
                'value_reference': 'mail.template,%d' % template.id})
            where = 'Company Property'
        else:
            self._manual_field('x_company_template_id', company_dependent=True)
            self.partner.x_company_template_id = template
            where = 'Contact'
        self._flush()
        self.Report._register_hook()
        self._assert_used(template, where)

    def test_view_comes_back_and_is_admin_only(self):
        # removing an app drops its columns with CASCADE, the view with them
        self.env.cr.execute('DROP VIEW mail_template_usage_report')
        self.Report._register_hook()
        self.assertTrue(self.Report.search_count([]) >= 0)
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Ali', 'login': 'mtur_ali'})
        report = self.Report.with_user(user)
        if hasattr(report, 'has_access'):  # 18.0 and later
            self.assertFalse(report.has_access('read'))
        else:
            self.assertFalse(report.check_access_rights('read', raise_exception=False))
