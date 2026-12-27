# -*- coding: utf-8 -*-
# Part of mail_outgoing_auto_bcc. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo import models, tools

from .ir_mail_server import AutoCopyState

_logger = logging.getLogger(__name__)

# Mail belonging to these models carries security-sensitive content (password
# reset links, signup/invitation tokens) and is never auto-copied.
NEVER_COPY_MODELS = ('res.users', 'portal.wizard.user')
# Any other mail with a link to set a password is not copied either.
# (auth_signup_token is in the "View" button of mail to a customer without
# login when free signup is on: whoever opens it can create that account)
TOKEN_URL_MARKERS = ('/web/signup', '/web/reset_password')


class MailMail(models.Model):
    _inherit = 'mail.mail'

    def _auto_copy_company_key(self):
        """Effective company for the auto CC/BCC of this single mail.

        Returns the id of the company whose settings apply, or 0 when the
        mail must never be copied. The company of the document wins (one
        company's invoice must not reach another company's archive), then the
        company Odoo noted on the message, then the author's company.
        """
        self.ensure_one()
        body = '%s %s' % (self.body_html or '', self.body or '')
        if self.model in NEVER_COPY_MODELS or any(marker in body for marker in TOKEN_URL_MARKERS):
            return 0
        if self.model and self.res_id and self.model in self.env:
            record = self.env[self.model].sudo().browse(self.res_id).exists()
            field = record._fields.get('company_id')
            if record and field and field.comodel_name == 'res.company' and record.company_id:
                return record.company_id.id
        company = 'record_company_id' in self._fields and self.record_company_id
        return (company or self.create_uid.company_id or self.env.company).id

    def _auto_copy_context(self):
        """Context read back by ``ir.mail_server`` when this mail is sent."""
        try:
            addresses = tools.email_split('%s,%s' % (self.email_to or '', self.email_cc or ''))
            for partner in self.recipient_ids:
                addresses += tools.email_split(partner.email or '')
            recipients = set((tools.email_normalize(a) or a).lower() for a in addresses)
            key = self._auto_copy_company_key()
        except Exception:
            # never block the mail; when in doubt, do not copy it
            _logger.exception("mail_outgoing_auto_bcc: mail %s is sent without copy", self.id)
            recipients, key = set(), 0
        return {
            'mail_auto_copy_company_id': key,
            'mail_auto_copy_state': AutoCopyState(recipients),
        }

    def _send(self, *args, **kwargs):
        """Send mail by mail, each with its own company and copy state.

        One mail.mail can become several SMTP messages (one per recipient);
        the shared state makes sure only one of them carries the copy.
        """
        if not self:
            return super(MailMail, self)._send(*args, **kwargs)
        res = True
        for mail in self:
            res = super(
                MailMail, mail.with_context(**mail._auto_copy_context()),
            )._send(*args, **kwargs)
        return res
