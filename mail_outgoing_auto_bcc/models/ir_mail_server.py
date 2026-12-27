# -*- coding: utf-8 -*-
# Part of mail_outgoing_auto_bcc. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import copy
import logging
import re
import smtplib

from odoo import models, tools
from odoo.addons.base.models.ir_mail_server import extract_rfc2822_addresses

_logger = logging.getLogger(__name__)

# Per-company ir.config_parameter keys. Text parameters must be read/written
# explicitly (get_values/set_values): binding them with config_parameter=
# would re-serve the field default whenever the stored value is falsy, so an
# emptied setting could never be saved.
PARAM_CC = 'mail_outgoing_auto_bcc.cc.%d'
PARAM_BCC = 'mail_outgoing_auto_bcc.bcc.%d'

# The "View" button of quotations, invoices etc. to a customer without an account
# lets the reader create that account. The copy mailbox gets the email without it.
SIGNUP_TOKEN_RE = re.compile(r'(auth_signup_token=)[^&"\'\s<>)\]]+')


def _text_parts(message):
    return [part for part in message.walk()
            if part.get_content_maintype() == 'text' and not part.get_filename()]


def _has_signup_token(message):
    try:
        return any(SIGNUP_TOKEN_RE.search(part.get_content()) for part in _text_parts(message))
    except Exception:
        # unreadable text: treat it like a token mail, whose copy can fail safely
        return True


def _without_signup_token(message):
    message = copy.deepcopy(message)
    for part in _text_parts(message):
        text = part.get_content()
        clean = SIGNUP_TOKEN_RE.sub(r'\1removed', text)
        if clean != text:
            part.set_content(clean, subtype=part.get_content_subtype(), charset='utf-8')
    return message


def _parse_address_list(raw):
    """Split a comma-separated address list leniently.

    Whitespace and empty tokens are dropped; tokens that do not normalize to
    a valid email address are ignored so a malformed setting can never break
    sending. A non-ASCII mailbox name is ignored too: a mail server without
    SMTPUTF8 would refuse the whole email. International domains are encoded
    the way Odoo puts them on the envelope. Returned addresses are unique.
    """
    result = []
    for token in (raw or '').split(','):
        normalized = tools.email_normalize(token.strip())
        for address in extract_rfc2822_addresses(normalized or '')[:1]:
            if all(ord(char) < 128 for char in address) and address not in result:
                result.append(address)
    return result


class AutoCopyState(object):
    """What one mail.mail shares between the SMTP messages it is sent as."""

    def __init__(self, recipients):
        self.recipients = recipients  # the mail's own recipients, normalized
        self.done = False             # the copy has already left


class AutoCopySession(object):
    """SMTP session that does not let an accepted copy hide a refusal.

    ``send_message`` only raises when *every* address is refused, so with a
    copy on the envelope a refused customer would be reported as sent.
    """

    def __init__(self, session, copies, state):
        self._session = session
        self._copies = copies
        self._state = state

    def __getattr__(self, name):
        return getattr(self._session, name)

    def _send_token_mail(self, message, from_addr, to_addrs, *args, **kwargs):
        """The customer gets the email as it is, the copy leaves on its own."""
        copies = [a for a in to_addrs if a.lower() in self._copies]
        real = [a for a in to_addrs if a.lower() not in self._copies]
        refused = self._session.send_message(message, from_addr, real, *args, **kwargs)
        try:
            self._session.send_message(
                _without_signup_token(message), from_addr, copies, *args, **kwargs)
            if self._state:
                self._state.done = True
        except Exception:
            _logger.warning('mail_outgoing_auto_bcc: the copy could not be sent', exc_info=True)
        return refused

    def send_message(self, message, from_addr, to_addrs, *args, **kwargs):
        if self._copies and _has_signup_token(message):
            return self._send_token_mail(message, from_addr, to_addrs, *args, **kwargs)
        refused = self._session.send_message(
            message, from_addr, to_addrs, *args, **kwargs)
        if self._state:
            self._state.done = True
        real = [a for a in to_addrs if a.lower() not in self._copies]
        if refused and real and all(a in refused for a in real):
            raise smtplib.SMTPRecipientsRefused(refused)
        return refused


class IrMailServer(models.Model):
    _inherit = 'ir.mail_server'

    def _auto_copy_lists(self):
        """Return (cc_list, bcc_list) configured for the mail being sent.

        ``mail.mail._send`` resolves the effective company PER MAIL (from the
        mail's author) and passes it down through the
        ``mail_auto_copy_company_id`` context key, so queue-cron flushes in a
        multi-company database never apply one company's copy addresses to
        another company's mail. The key set to 0 means "never copy this mail"
        (security-sensitive mail such as password resets). Only mail sent
        outside the mail.mail stack falls back to ``self.env.company``.
        """
        ctx_company_id = self.env.context.get('mail_auto_copy_company_id')
        if ctx_company_id == 0:
            return [], []
        company_id = ctx_company_id or self.env.company.id
        icp = self.env['ir.config_parameter'].sudo()
        return (
            _parse_address_list(icp.get_param(PARAM_CC % company_id)),
            _parse_address_list(icp.get_param(PARAM_BCC % company_id)),
        )

    def send_email(self, message, *args, **kwargs):
        """Append the configured automatic CC / BCC to the outgoing message.

        Hooking the lowest common send point means every email leaving
        through Odoo's mail stack gets the copy: chatter notifications,
        composer mail, templates and the mail queue alike. Any failure while
        applying the copy is logged and the message is sent unchanged -
        this module must never break outgoing mail.
        """
        record, copies = self, []
        try:
            # without a session of its own the copy cannot be sent separately
            if kwargs.get('smtp_session') or not _has_signup_token(message):
                record, copies = self._auto_copy_apply(message)
        except Exception:
            _logger.exception(
                "mail_outgoing_auto_bcc: could not apply the automatic "
                "copy; sending the message unchanged")
        state = self.env.context.get('mail_auto_copy_state')
        if copies and kwargs.get('smtp_session'):
            kwargs['smtp_session'] = AutoCopySession(
                kwargs['smtp_session'], copies, state)
        res = super(IrMailServer, record).send_email(message, *args, **kwargs)
        if copies and state and not kwargs.get('smtp_session'):
            state.done = True
        return res

    def _auto_copy_apply(self, message):
        """Add configured addresses to the Cc / Bcc headers of ``message``.

        Addresses already present in To / Cc / Bcc, or among the recipients
        of the same mail.mail, are skipped (case-insensitive). A mail.mail is
        sent as one SMTP message per recipient: the copy is delivered with the
        first one that works, later ones only show the Cc header.

        Returns ``(records, copies)``: the recordset to run ``send_email`` on
        and the addresses added to the envelope. When the caller restricted
        deliverable recipients through the ``send_validated_to`` context
        (mail.mail does since 16.0), the added addresses are appended to it,
        otherwise they would be silently dropped from the SMTP envelope.
        """
        cc_conf, bcc_conf = self._auto_copy_lists()
        if not cc_conf and not bcc_conf:
            return self, []  # fast path: feature not configured

        validated_to = self.env.context.get('send_validated_to')
        state = self.env.context.get('mail_auto_copy_state')
        done = bool(state and state.done)
        existing = set()
        deliverable = False
        for header in ('To', 'Cc', 'Bcc'):
            value = str(message[header] or '')
            for addr in tools.email_split(value):
                existing.add((tools.email_normalize(addr) or addr).lower())
            deliverable = deliverable or any(
                not validated_to or addr in validated_to
                for addr in extract_rfc2822_addresses(value))
        # without a real recipient Odoo must fail the mail, not send the copy
        # alone and report it as sent
        if not deliverable or (done and not validated_to):
            return self, []
        if state:
            existing |= state.recipients

        added = []

        def _new_addresses(configured):
            fresh = []
            for addr in configured:
                if addr.lower() not in existing:
                    existing.add(addr.lower())
                    fresh.append(addr)
                    added.append(addr.lower())
            return fresh

        new_cc = _new_addresses(cc_conf)
        new_bcc = [] if done else _new_addresses(bcc_conf)
        if new_cc:
            self._auto_copy_extend_header(message, 'Cc', new_cc)
        if new_bcc:
            self._auto_copy_extend_header(message, 'Bcc', new_bcc)

        if done:
            return self, []
        if added and validated_to:
            return self.with_context(
                send_validated_to=list(validated_to) + new_cc + new_bcc), added
        return self, added

    @staticmethod
    def _auto_copy_extend_header(message, name, addresses):
        """Merge ``addresses`` into the ``name`` header of ``message``."""
        current = str(message[name] or '')
        del message[name]
        joined = ', '.join(addresses)
        message[name] = '%s, %s' % (current, joined) if current else joined
