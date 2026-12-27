# -*- coding: utf-8 -*-
# Part of mail_template_usage_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import functools
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


def _write_usage(registry, pending):
    """Add the sends of a committed transaction to the templates.

    Written in raw SQL on purpose: going through ``write()`` would move
    ``mail.template.write_date`` on every send and destroy the "customised
    since installation" signal the report is built on. Each try is a short
    transaction of its own, so a concurrent sender only costs a retry, and
    statistics are never the reason an email fails.
    """
    for attempt in range(5, 0, -1):
        try:
            with registry.cursor() as cr:
                for template_id in sorted(pending):
                    count, first, last = pending[template_id]
                    cr.execute("""
                        UPDATE mail_template
                           SET mtur_send_count = COALESCE(mtur_send_count, 0) + %s,
                               mtur_first_used = LEAST(mtur_first_used, %s),
                               mtur_last_used = GREATEST(mtur_last_used, %s)
                         WHERE id = %s
                    """, (count, first, last, template_id))
            pending.clear()
            return
        except Exception:  # pylint: disable=broad-except
            if attempt == 1:
                _logger.warning(
                    "mail_template_usage_report: could not record usage for "
                    "templates %s", sorted(pending), exc_info=True)


class MailTemplate(models.Model):
    _inherit = 'mail.template'

    # Why these columns exist at all
    # ------------------------------
    # Odoo core keeps NO link between a sent email and the template that
    # produced it: neither mail.mail nor mail.message has a template field on
    # 14.0-20.0 (checked, not assumed). This module adds that link, but a
    # stored link alone is not enough: mail.template.auto_delete defaults to
    # True and mail.mail.unlink() cascades onto its mail.message, so the most
    # heavily used templates erase their own evidence seconds after sending.
    # These counters are therefore stamped when the message is created, before
    # anything can delete it. They only ever count sends that happened after
    # this module was installed - the report says so explicitly.
    mtur_send_count = fields.Integer(
        string='Emails Produced', readonly=True, copy=False, default=0,
        help="How many emails/messages were produced from this template since "
             "the Email Template Usage Report module was installed. Sends that "
             "happened before that cannot be counted: Odoo keeps no record of "
             "which template an email came from.")
    mtur_first_used = fields.Datetime(
        string='First Used', readonly=True, copy=False,
        help="First send recorded for this template, i.e. when usage tracking "
             "actually started to see it.")
    mtur_last_used = fields.Datetime(
        string='Last Used', readonly=True, copy=False,
        help="Most recent send recorded for this template.")

    # ------------------------------------------------------------------
    # Usage tracking
    # ------------------------------------------------------------------
    def _mtur_tracked(self):
        """Return ``self`` carrying the context key that makes every mail and
        message created downstream point back to this template."""
        if len(self) != 1 or self.env.context.get('mtur_template_id') == self.id:
            return self
        return self.with_context(mtur_template_id=self.id)

    @api.model
    def _mtur_register_use(self, counts):
        """Remember ``{template_id: number_of_new_messages}`` and record it
        once the transaction is committed.

        Updating the template inside the sending transaction would lock its row
        until the end: everybody else sending the same template would wait, and
        then lose their count on the concurrent update.
        """
        if not counts:
            return
        callbacks = self.env.cr.postcommit
        pending = callbacks.data.get('mtur_usage')
        if pending is None:
            pending = callbacks.data['mtur_usage'] = {}
            callbacks.add(functools.partial(
                _write_usage, self.env.registry, pending))
        now = fields.Datetime.now()
        for template_id, count in counts.items():
            previous = pending.get(template_id, (0, now))
            pending[template_id] = (previous[0] + count, previous[1], now)

    # ------------------------------------------------------------------
    # Send entry points
    # ------------------------------------------------------------------
    def send_mail(self, *args, **kwargs):
        return super(MailTemplate, self._mtur_tracked()).send_mail(*args, **kwargs)

    def send_mail_batch(self, *args, **kwargs):
        return super(MailTemplate, self._mtur_tracked()).send_mail_batch(*args, **kwargs)
