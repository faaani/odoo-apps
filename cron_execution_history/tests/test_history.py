# -*- coding: utf-8 -*-
# Part of cron_execution_history. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta
from unittest.mock import patch

from odoo import SUPERUSER_ID, api, fields, release, sql_db
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

MODULE = 'odoo.addons.cron_execution_history.models.cron_execution_history'
SERIES = release.version_info[0]


@tagged('post_install', '-at_install')
class TestCronExecutionHistory(TransactionCase):

    def setUp(self):
        super().setUp()
        self.History = self.env['cron.execution.history']

    def _test_mode(self):
        """Let the cursors opened by the scheduler see the test's own data."""
        if hasattr(self, 'enter_registry_test_mode'):
            mode = self.enter_registry_test_mode()
            mode.__enter__()
            self.addCleanup(mode.__exit__, None, None, None)
        else:
            self.registry.enter_test_mode(self.cr)
            self.addCleanup(self.registry.leave_test_mode)

    def _set(self, key, value):
        icp = self.env['ir.config_parameter'].sudo()
        setter = icp.set_str if SERIES >= 20 else icp.set_param
        setter('cron_execution_history.%s' % key, value)

    def _cron(self, name, code):
        values = {
            'name': name,
            'model_id': self.env.ref('base.model_res_partner').id,
            'state': 'code',
            'code': code,
            'user_id': SUPERUSER_ID,
            'interval_number': 1,
            'interval_type': 'days',
            'nextcall': fields.Datetime.now() - timedelta(minutes=5),
        }
        if 'numbercall' in self.env['ir.cron']._fields:
            values['numbercall'] = -1
        return self.env['ir.cron'].create(values)

    def _schedule(self, cron):
        """Run one job the way the scheduler does and return its ir_cron row."""
        self.env.flush_all() if SERIES >= 16 else cron.flush()
        query = "SELECT * FROM ir_cron WHERE id = %s"
        self.cr.execute(query, [cron.id])
        job = self.cr.dictfetchone()
        job.update(done=0, remaining=0, timed_out_counter=0)
        model = self.registry['ir.cron']
        with self.registry.cursor() as cron_cr:
            if SERIES >= 19:
                model._process_job(cron_cr, job)
            elif SERIES >= 15:
                model._process_job(self.registry._db, cron_cr, job)
            else:
                model._process_job(cron_cr, job, cron_cr)
        self.env.invalidate_all() if SERIES >= 16 else self.env.cache.invalidate()
        self.cr.execute(query, [cron.id])
        return self.cr.dictfetchone()

    def _runs(self, cron):
        return self.History.search([('cron_ref', '=', cron.id)])

    def _partners(self, name):
        return self.env['res.partner'].search_count([('name', '=', name)])

    def test_scheduled_success_and_failure(self):
        self._test_mode()
        good = self._cron('History good', "env['res.partner'].create({'name': 'cron-good'})")
        bad = self._cron('History bad', "env['res.partner'].create({'name': 'cron-bad'})\n"
                                        "raise UserError('supplier is offline')")
        before = fields.Datetime.now()
        for cron in (good, bad):
            row = self._schedule(cron)
            self.assertTrue(row['active'])
            self.assertGreater(row['nextcall'], before, 'the job must be rescheduled')

        run = self._runs(good)
        self.assertEqual(run.mapped('state'), ['success'])
        self.assertFalse(run.error_message)
        run = self._runs(bad)
        self.assertEqual(run.mapped('state'), ['failure'])
        self.assertEqual(run.error_type, 'UserError')
        self.assertIn('supplier is offline', run.error_message)
        self.assertIn('Traceback', run.error_traceback)
        # Odoo's own handling is untouched: kept work stays, failed work goes
        self.assertEqual(self._partners('cron-good'), 1)
        self.assertEqual(self._partners('cron-bad'), 0)
        if SERIES >= 18:
            self.cr.execute("SELECT failure_count FROM ir_cron WHERE id = %s", [bad.id])
            self.assertEqual(self.cr.fetchone()[0], 1)

    def test_broken_recorder_does_not_change_the_job(self):
        self._test_mode()
        good = self._cron('History good', "env['res.partner'].create({'name': 'cron-good'})")
        bad = self._cron('History bad', "raise UserError('boom')")
        with patch(MODULE + '.parse_config', side_effect=RuntimeError('recorder bug')), \
                self.assertLogs(MODULE, 'ERROR'):
            before = fields.Datetime.now()
            for cron in (good, bad):
                row = self._schedule(cron)
                self.assertTrue(row['active'])
                self.assertGreater(row['nextcall'], before)
        self.assertEqual(self._partners('cron-good'), 1)
        self.assertFalse(self._runs(good))
        self.assertFalse(self._runs(bad))

    def test_settings_limit_what_is_recorded(self):
        self._test_mode()
        good = self._cron('History good', "pass")
        bad = self._cron('History bad', "raise UserError('boom')")
        self._set('log_success', 'False')
        self._schedule(good)
        self._schedule(bad)
        self.assertFalse(self._runs(good))
        self.assertEqual(self._runs(bad).mapped('state'), ['failure'])
        self._set('enabled', 'False')
        self._schedule(bad)
        self.assertEqual(len(self._runs(bad)), 1)

    def test_run_manually_is_recorded_once(self):
        self._test_mode()
        good = self._cron('History good', "pass")
        bad = self._cron('History bad', "raise UserError('boom')")
        good.method_direct_trigger()
        try:
            # up to 18.0 the error reaches the caller, from 19.0 it is returned
            bad.method_direct_trigger()
        except UserError:
            pass
        self.assertEqual(self._runs(good).mapped('state'), ['success'])
        self.assertEqual(self._runs(bad).mapped('state'), ['failure'])

    def test_run_manually_on_a_busy_job_is_not_a_failure(self):
        """The scheduler is running the job: "Run Manually" is refused, so there
        is no run to record."""
        cron = self.env.ref('cron_execution_history.ir_cron_gc_execution_history')
        count = len(self._runs(cron))
        self._test_mode()
        with sql_db.db_connect(self.cr.dbname).cursor() as scheduler:
            scheduler.execute("SELECT id FROM ir_cron WHERE id = %s FOR UPDATE", [cron.id])
            with self.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                # not assertRaises: its savepoint would also undo a recorded row
                try:
                    env['ir.cron'].browse(cron.id).method_direct_trigger()
                    self.fail('a busy job must not run')
                except UserError:
                    pass
            scheduler.rollback()
        self.assertEqual(len(self._runs(cron)), count)

    def test_retention_deletes_only_old_rows_oldest_first(self):
        now = fields.Datetime.now()
        old, older, recent = [self.History.create({
            'cron_ref': 999999, 'cron_name': 'x', 'state': 'success',
            'start_time': now - timedelta(days=days),
        }) for days in (40, 90, 5)]
        self._set('retention_days', '0')
        self.assertEqual(self.History._gc_execution_history(), 0)
        self._set('retention_days', '30')
        with patch.object(self.cr, 'commit', lambda: None):
            with patch(MODULE + '.GC_BATCH_LIMIT', 1), patch(MODULE + '.GC_MAX_BATCHES', 1):
                self.History._gc_execution_history()
            self.assertFalse(older.exists())
            self.assertTrue(old.exists())
            self.History._gc_execution_history()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_history_is_for_administrators_only(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Plain employee', 'login': 'history-employee'})
        with self.assertRaises(AccessError):
            self.History.with_user(user).search([])
