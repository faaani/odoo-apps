# -*- coding: utf-8 -*-
# Part of cron_watchdog_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged


class Common:

    def _setup_jobs(self):
        # the other jobs of the database must not take part
        self.env['ir.cron'].search([]).write({'watchdog_exempt': True})
        self.env['res.users'].browse(self.env.ref('base.user_admin').id).email = 'admin@example.com'

    def _job(self, name, due_in_minutes, **vals):
        """A daily job, last changed long ago."""
        values = {
            'name': name, 'model_id': self.env.ref('base.model_res_partner').id,
            'state': 'code', 'code': 'pass', 'interval_number': 1, 'interval_type': 'days',
            'nextcall': fields.Datetime.now() + timedelta(minutes=due_in_minutes),
        }
        if 'numbercall' in self.env['ir.cron']._fields:
            values['numbercall'] = -1
        values.update(vals)
        job = self.env['ir.cron'].create(values)
        self._set(job, "write_date = now() at time zone 'UTC' - interval '2 days'")
        return job

    def _reload(self):
        """Write pending changes and forget the cache (SQL changes it)."""
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
            self.env.invalidate_all()
        else:  # <= 15.0
            self.env['base'].flush()
            self.env.cache.invalidate()

    def _set(self, job, sql, *args):
        self._reload()
        self.env.cr.execute('UPDATE ir_cron SET %s WHERE id = %%s' % sql, args + (job.id,))
        self._reload()

    def _fail(self, job):
        """What the scheduler leaves behind after a run that raised."""
        self._set(job, "lastcall = now() at time zone 'UTC' - interval '1 minute'")
        if 'failure_count' in job._fields:
            self._set(job, 'failure_count = 1')
        else:
            with patch.object(type(self.env.cr), 'rollback', lambda cr: None):
                self.env['ir.cron']._handle_callback_exception(job.name, 0, job.id, ValueError())

    def _mails(self):
        return self.env['mail.mail'].sudo().search([('subject', 'like', 'Odoo alert')])


@tagged('post_install', '-at_install')
class TestWatchdog(Common, TransactionCase):

    def setUp(self):
        super().setUp()
        self._setup_jobs()
        # keep the alerts so that they can be read
        patcher = patch.object(type(self.env['mail.mail']), 'send', lambda mail, *a, **kw: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _check(self):
        return self.env['ir.cron']._watchdog_check()

    def test_healthy_paused_and_long_interval_jobs(self):
        self._job('Due soon', 5)
        self._job('A little late', -30)
        self._job('Monthly', 20 * 24 * 60, interval_type='months',
                  lastcall=fields.Datetime.now() - timedelta(days=10))
        paused = self._job('Paused', -3000, active=False)
        self._fail(paused)
        self._job('Excluded', -3000, watchdog_exempt=True)
        # switched on again a moment ago: its nextcall is still the old one
        self._job('Just resumed', -3000).write({'priority': 4})
        self.assertEqual(self._check(), [])
        self.assertFalse(self._mails())

    def test_overdue_job_is_mailed_once(self):
        job = self._job('Late', -120)
        self.assertEqual(self._check(), ['Late'])
        self.assertEqual(self._check(), [])
        self.assertEqual(len(self._mails()), 1)
        self.assertEqual(self._mails().email_to, 'admin@example.com')
        self.assertIn('UTC', self._mails().body_html)
        job.watchdog_last_alert = fields.Datetime.now() - timedelta(hours=25)
        self._set(job, "write_date = now() at time zone 'UTC' - interval '2 days'")
        self.assertEqual(self._check(), ['Late'])

    def test_failing_job_is_mailed_once_until_it_recovers(self):
        # Odoo has already planned the next run, so the job is never overdue
        job = self._job('Failing', 24 * 60)
        self._fail(job)
        self.assertEqual(self._check(), ['Failing'])
        self.assertIn('last run failed', self._mails().body_html)
        self.assertEqual(self._check(), [])
        self.assertEqual(len(self._mails()), 1)
        # the next run succeeds
        self._set(job, "lastcall = now() at time zone 'UTC' + interval '1 minute', watchdog_last_alert = NULL")
        if 'failure_count' in job._fields:
            self._set(job, 'failure_count = 0')
        self.assertEqual(self._check(), [])

    def test_stuck_job_is_mailed_once(self):
        job = self._job('Stuck', -120)
        Cron = type(self.env['ir.cron'])
        with patch.object(Cron, '_watchdog_idle', lambda self, crons: crons - job):
            # first sight: it may have started a moment ago
            self.assertEqual(self._check(), [])
            later = fields.Datetime.now() + timedelta(minutes=61)
            with patch.object(fields.Datetime, 'now', lambda *a: later):
                self.assertEqual(self._check(), ['Stuck'])
                self.assertEqual(self._check(), [])
        self.assertEqual(len(self._mails()), 1)
        self.assertIn('still running', self._mails().body_html)

    def test_alert_that_could_not_be_sent_is_tried_again(self):
        job = self._job('Late', -120)

        def refuse(mail, *args, **kwargs):
            mail.write({'state': 'exception'})

        with patch.object(type(self.env['mail.mail']), 'send', refuse):
            self.assertEqual(self._check(), [])
        self.assertFalse(job.watchdog_last_alert)
        self.assertFalse(self._mails())
        self.assertEqual(self._check(), ['Late'])

    def test_page_load_check_is_throttled(self):
        """The check that runs when somebody opens Odoo (scheduler dead)."""
        self.env['ir.config_parameter'].search(
            [('key', '=', 'cron_watchdog_alert.last_web_check')]).unlink()
        self._job('Late', -120)
        self.assertTrue(self.env['ir.cron']._watchdog_web_tick())
        self._job('Later', -120)
        self.assertFalse(self.env['ir.cron']._watchdog_web_tick())
        self.assertEqual(len(self._mails()), 1)
