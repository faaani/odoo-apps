# -*- coding: utf-8 -*-
# Part of database_neutralize_toggle. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.service import server
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import config

from odoo.addons.database_neutralize_toggle import _restore_snapshot


@tagged('post_install', '-at_install')
class TestSandboxMode(TransactionCase):

    def setUp(self):
        super(TestSandboxMode, self).setUp()
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param('database.is_neutralized', False)
        self.server = self.env['ir.mail_server'].create({'name': 'Real', 'smtp_host': 'smtp.example.com'})
        self.settings = self.env['res.config.settings'].with_user(self.env.ref('base.user_admin')).create({})

    def _connect(self):
        MailServer = self.env['ir.mail_server']
        return getattr(MailServer, '_connect__', None) or MailServer.connect

    def test_no_email_leaves(self):
        self._connect()()  # as usual
        self.settings._sandbox_neutralize()
        self.assertFalse(self.server.active)
        with self.assertRaisesRegex(UserError, 'Sandbox Mode'):
            self._connect()()
        self.settings._sandbox_restore()
        self.assertTrue(self.server.active)
        self._connect()()

    def test_no_email_leaves_without_any_server(self):
        """ Odoo would use the server of its configuration file. """
        self.server.unlink()
        self.settings._sandbox_neutralize()
        with self.assertRaisesRegex(UserError, 'Sandbox Mode'):
            self._connect()()

    def test_server_used_by_a_template(self):
        if 'mail.template' not in self.env:
            self.skipTest('Email templates are not installed')
        template = self.env['mail.template'].create({
            'name': 'T', 'model_id': self.env.ref('base.model_res_partner').id, 'mail_server_id': self.server.id})
        self.settings._sandbox_neutralize()
        self.assertFalse(self.server.active)
        self.settings._sandbox_restore()
        self.assertTrue(self.server.active)
        self.assertEqual(template.mail_server_id, self.server)

    def test_cleaned_in_the_meantime(self):
        """ Odoo's cleanup for test copies ran: do not switch the real servers and jobs on again. """
        cron = self.env.ref('base.autovacuum_job')
        cron.active = True
        self.settings._sandbox_neutralize()
        self.params.set_param('database.is_neutralized', 'true')
        self.settings._sandbox_restore()
        self.assertFalse(self.settings._sandbox_is_active())
        self.assertFalse(self.server.active or cron.active)

    def test_cleaned_before(self):
        self.params.set_param('database.is_neutralized', 'true')
        self.settings._sandbox_neutralize()
        self.settings._sandbox_restore()
        self.assertTrue(self.server.active, "This was the state before Sandbox Mode")

    def test_uninstall(self):
        self.settings._sandbox_neutralize()
        _restore_snapshot(self.env)
        self.assertTrue(self.server.active)
        self.settings._sandbox_neutralize()
        self.params.set_param('database.is_neutralized', 'true')
        _restore_snapshot(self.env)
        self.assertFalse(self.server.active)
        self.assertFalse(self.params.search([('key', '=like', 'database_neutralize_toggle.%')]))

    def _flags(self):
        return {(model, record.id): record.active
                for model in ('ir.mail_server', 'fetchmail.server', 'ir.cron') if model in self.env
                for record in self.env[model].with_context(active_test=False).search([])}

    def _save(self, on):
        self.settings.create({'sandbox_mode': on}).execute()

    def test_exact_restore(self):
        """ Saving the settings puts back what was active before, and nothing else. """
        cron = self.env.ref('base.autovacuum_job')
        cron.active = False
        off = self.env['ir.mail_server'].create({'name': 'Old', 'smtp_host': 'old.example.com', 'active': False})
        before = self._flags()
        self._save(True)
        self.assertFalse(any(self._flags().values()))
        self._save(False)
        self.assertEqual(self._flags(), before)
        self.assertFalse(off.active or cron.active)

    def test_incoming_mail_job_comes_back(self):
        """ Odoo switches this job off when the last incoming server is archived. """
        if 'fetchmail.server' not in self.env:
            self.skipTest('Incoming mail is not installed')
        server = self.env['fetchmail.server'].create({'name': 'In', 'server_type': 'imap', 'server': 'imap.example.com'})
        server.write({'state': 'done'})
        cron = self.env.ref('mail.ir_cron_mail_gateway_action', False) \
            or self.env.ref('fetchmail.ir_cron_mail_gateway_action')
        self.assertTrue(cron.active)
        before = self._flags()
        self._save(True)
        self.assertFalse(server.active or cron.active)
        self._save(False)
        self.assertTrue(cron.active)
        self.assertEqual(self._flags(), before)

    def test_other_settings_do_not_switch_jobs(self):
        """ Some apps switch their own job on or off every time the settings are saved. """
        cron = self.env.ref('base.autovacuum_job')
        cron.active = True
        Settings = type(self.settings)
        set_values = Settings.set_values
        wanted = []

        def other_app(records):
            set_values(records)
            cron.active = wanted[-1]

        with patch.object(Settings, 'set_values', other_app):
            wanted.append(True)
            self._save(True)
            self.assertFalse(cron.active)
            self._save(True)
            self.assertFalse(cron.active, "Saving again keeps it off")
            wanted.append(False)  # its form showed the job as off
            self._save(False)
            self.assertTrue(cron.active)


@tagged('post_install', '-at_install')
class TestSandboxBanner(HttpCase):

    def setUp(self):
        super(TestSandboxBanner, self).setUp()
        # Started with --http-port=0, Odoo 17 does not know which port it got.
        httpd = getattr(server.server, 'httpd', None)
        if httpd:
            port = patch.dict(config.options, {'http_port': httpd.server_port})
            port.start()
            self.addCleanup(port.stop)

    def test_banner(self):
        self.authenticate('admin', 'admin')
        settings = self.env['res.config.settings'].with_user(self.env.ref('base.user_admin')).create({})
        self.assertNotIn('o_database_neutralize_banner', self.url_open('/web').text)
        settings._sandbox_neutralize()
        response = self.url_open('/web')
        self.assertEqual(response.status_code, 200)
        self.assertIn('o_database_neutralize_banner', response.text)
