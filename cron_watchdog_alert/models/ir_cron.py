# -*- coding: utf-8 -*-
# Part of cron_watchdog_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import html_escape, str2bool

_logger = logging.getLogger(__name__)

PARAM_ENABLED = 'cron_watchdog_alert.enabled'
PARAM_LAG_MINUTES = 'cron_watchdog_alert.lag_minutes'
PARAM_LAST_WEB_CHECK = 'cron_watchdog_alert.last_web_check'
PARAM_RUNNING = 'cron_watchdog_alert.running'
PARAM_FAILED = 'cron_watchdog_alert.failed.'
DEFAULT_LAG_MINUTES = 60
MIN_LAG_MINUTES = 15
REALERT_HOURS = 24
WEB_CHECK_EVERY_MINUTES = 15


class IrCron(models.Model):
    _inherit = 'ir.cron'

    watchdog_exempt = fields.Boolean(
        string='Exclude from Watchdog',
        default=False,
        help='Do not alert administrators when this scheduled action is overdue.',
    )
    watchdog_last_alert = fields.Datetime(
        string='Last Watchdog Alert',
        readonly=True,
        copy=False,
    )

    @api.model
    def _watchdog_config(self):
        icp = self.env['ir.config_parameter'].sudo()
        try:
            enabled = str2bool(icp.get_param(PARAM_ENABLED, 'True'))
        except ValueError:
            enabled = True
        try:
            lag = int(icp.get_param(PARAM_LAG_MINUTES, DEFAULT_LAG_MINUTES))
        except (TypeError, ValueError):
            lag = DEFAULT_LAG_MINUTES
        return {'enabled': enabled, 'lag_minutes': max(lag, MIN_LAG_MINUTES)}

    @api.model
    def _handle_callback_exception(self, cron_name, server_action_id, job_id, job_exception):
        """Odoo only logs a failed job and schedules the next run: remember it."""
        res = super(IrCron, self)._handle_callback_exception(
            cron_name, server_action_id, job_id, job_exception)
        # Plain SQL: the ir_cron row is locked by the scheduler, and the ORM
        # cache may still hold what the failed job left behind.
        self.env.cr.execute("""
            INSERT INTO ir_config_parameter (key, value, create_uid, create_date, write_uid, write_date)
            VALUES (%s, %s, 1, now() at time zone 'UTC', 1, now() at time zone 'UTC')
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, write_date = EXCLUDED.write_date
        """, (PARAM_FAILED + str(job_id), fields.Datetime.to_string(fields.Datetime.now())))
        return res

    @api.model
    def _watchdog_failing_ids(self):
        """Jobs that have failed and have not run successfully since."""
        self.env.cr.execute("""
            SELECT c.id FROM ir_cron c
              JOIN ir_config_parameter p ON p.key = %s || c.id
             WHERE p.value >= to_char(c.lastcall, 'YYYY-MM-DD HH24:MI:SS')
        """, (PARAM_FAILED,))
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _watchdog_problem_crons(self, config):
        """Active, non-exempt jobs that are overdue or failing, as two
        recordsets (overdue, failing)."""
        cutoff = fields.Datetime.now() - timedelta(minutes=config['lag_minutes'])
        watched = [('active', '=', True), ('watchdog_exempt', '=', False)]
        watchdog = self.env.ref('cron_watchdog_alert.ir_cron_watchdog',
                                raise_if_not_found=False)
        if watchdog:  # it reports on the others, not itself
            watched.append(('id', '!=', watchdog.id))
        # write_date: a job that was just switched on again still has its old
        # nextcall, give the scheduler the same lag to pick it up.
        overdue = self.sudo().search(
            watched + [('nextcall', '<', cutoff), ('write_date', '<', cutoff)])
        failing = self.sudo().search(
            watched + [('id', 'in', self._watchdog_failing_ids())])
        return overdue, failing

    @api.model
    def _watchdog_idle(self, crons):
        """The jobs that are not running right now.

        The scheduler row-locks a job for its whole run, and writing to it from
        a web request would hang the page load until the job ends.
        """
        if not crons:
            return crons
        self.env.cr.execute(
            "SELECT id FROM ir_cron WHERE id = ANY(%s) "
            "FOR NO KEY UPDATE SKIP LOCKED", (crons.ids,))
        idle = {row[0] for row in self.env.cr.fetchall()}
        return crons.filtered(lambda c: c.id in idle)

    @api.model
    def _watchdog_stuck(self, running, config):
        """Among the overdue jobs that are running, those already seen running
        at least one lag ago. A running job's row cannot be written, so what
        was seen is kept in a system parameter.

        Returns (stuck jobs, new state).
        """
        now = fields.Datetime.now()
        icp = self.env['ir.config_parameter'].sudo()
        try:
            old = json.loads(icp.get_param(PARAM_RUNNING) or '{}')
        except ValueError:
            old = {}
        since = fields.Datetime.to_string(now - timedelta(minutes=config['lag_minutes']))
        realert = fields.Datetime.to_string(now - timedelta(hours=REALERT_HOURS))
        stuck, state = running.browse(), {}
        for cron in running:
            nextcall = fields.Datetime.to_string(cron.nextcall)
            entry = old.get(str(cron.id))
            if not entry or entry['nextcall'] != nextcall:
                entry = {'nextcall': nextcall, 'seen': fields.Datetime.to_string(now)}
            elif entry['seen'] <= since and entry.get('alerted', '') < realert:
                stuck |= cron
            state[str(cron.id)] = entry
        return stuck, state

    @api.model
    def _watchdog_check(self, source='cron'):
        """Find overdue, failing and stuck jobs and alert administrators.

        Returns the list of alerted cron names. Never raises: this is called
        from web requests too, where a watchdog problem must not break Odoo.
        """
        try:
            config = self._watchdog_config()
            if not config['enabled']:
                return []
            now = fields.Datetime.now()
            realert_cutoff = now - timedelta(hours=REALERT_HOURS)
            overdue, failing = self._watchdog_problem_crons(config)
            problems = overdue | failing
            idle = self._watchdog_idle(problems)
            # rate limit: one alert per cron per REALERT_HOURS
            due = idle.filtered(
                lambda c: not c.watchdog_last_alert
                or c.watchdog_last_alert < realert_cutoff)
            stuck, state = self._watchdog_stuck(overdue - idle, config)
            alerted = due | stuck
            if alerted and self._watchdog_notify_admins(due, stuck, failing, config):
                due.write({'watchdog_last_alert': now})
                for cron in stuck:
                    state[str(cron.id)]['alerted'] = fields.Datetime.to_string(now)
                for cron in alerted:
                    _logger.warning(
                        'Cron watchdog: %r is stalled or failing (nextcall %s, source: %s).',
                        cron.name, cron.nextcall, source)
            else:
                alerted = alerted.browse()
            icp = self.env['ir.config_parameter'].sudo()
            value = json.dumps(state, sort_keys=True)
            if value != (icp.get_param(PARAM_RUNNING) or '{}'):
                icp.set_param(PARAM_RUNNING, value)
            return alerted.mapped('name')
        except Exception:  # noqa: BLE001 — never break the caller (web request!)
            _logger.exception('Cron watchdog check failed.')
            return []

    @api.model
    def _watchdog_web_tick(self):
        """Throttled watchdog check for web requests. Never raises and never
        leaves the request transaction aborted.

        - Readonly cursors (18.0+ serve session_info from a readonly route on
          replica setups) are skipped entirely: no writes on a ro transaction.
        - The whole tick runs inside a savepoint and flushes before leaving it,
          so flush-time errors (throttle write races included) surface HERE,
          get rolled back to the savepoint, and the request stays healthy.
        """
        try:
            if getattr(self.env.cr, 'readonly', False):
                return False
            with self.env.cr.savepoint():
                icp = self.env['ir.config_parameter'].sudo()
                now = fields.Datetime.now()
                last = icp.get_param(PARAM_LAST_WEB_CHECK)
                due = True
                if last:
                    try:
                        due = fields.Datetime.from_string(last) < (
                            now - timedelta(minutes=WEB_CHECK_EVERY_MINUTES))
                    except ValueError:
                        due = True
                if due:
                    icp.set_param(PARAM_LAST_WEB_CHECK, fields.Datetime.to_string(now))
                    self._watchdog_check(source='web')
                    try:
                        self.env.flush_all()
                    except AttributeError:  # <= 15.0
                        self.flush()
                return due
        except Exception:  # noqa: BLE001 — never break page loads
            _logger.exception('Cron watchdog web tick failed.')
            return False

    @api.model
    def _watchdog_notify_admins(self, due, stuck, failing, config):
        """Send one email about these jobs. Return False if it did not go out."""
        admins = self.env['res.users'].sudo().search([
            ('active', '=', True),
            ('share', '=', False),
        ]).filtered(lambda u: u.has_group('base.group_system') and u.email)
        if not admins:
            _logger.warning(
                'Cron watchdog: %s problem(s) found but no administrator '
                'has an email address — nobody was notified.', len(due | stuck))
            return False
        rows = []
        for cron in due | stuck:
            if cron in stuck:
                reason = _('still running, it was due at %s UTC') % cron.nextcall
            elif cron in failing:
                reason = _('the last run failed, see the server log')
            else:
                reason = _('should have run at %s UTC') % cron.nextcall
            rows.append('<li><b>%s</b> — %s</li>' % (html_escape(cron.name), html_escape(reason)))
        body = _(
            '%(count)s scheduled action(s) need your attention. They are failing, '
            'or were due more than %(lag)s minutes ago and have not finished.'
        ) % {'count': len(rows), 'lag': config['lag_minutes']}
        # force_send: if the cron worker is dead, the mail queue is dead too —
        # the email must go out within this very transaction/request.
        # email_from: else it would be sent in the name of whoever loaded the page.
        mail = self.env['mail.mail'].sudo().create({
            'subject': _('Odoo alert: scheduled actions are stalled or failing'),
            'email_from': self.env.company.sudo().email_formatted or admins[0].email_formatted,
            'email_to': ','.join(admins.mapped('email')),
            'auto_delete': True,
            'body_html': '<p>%s</p><ul>%s</ul>' % (body, ''.join(rows)),
        })
        mail.send(raise_exception=False)
        if mail.exists() and mail.state == 'exception':
            mail.unlink()  # not delivered: try again at the next check
            return False
        return True
