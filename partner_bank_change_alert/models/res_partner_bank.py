# -*- coding: utf-8 -*-
# Part of partner_bank_change_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import html_escape, str2bool

_logger = logging.getLogger(__name__)

PARAM_ENABLED = 'partner_bank_change_alert.enabled'
PARAM_GROUP_ID = 'partner_bank_change_alert.group_id'
# A write of one of these may change where money goes. Not every series has
# every field, and Odoo 20 renamed some of them. The sanitized number is
# listed because Odoo accepts a write on it as a write of the account number.
TRIGGER_FIELDS = (
    'acc_number', 'account_number',
    'sanitized_acc_number', 'sanitized_account_number',
    'acc_holder_name', 'holder_name',
    'partner_id', 'bank_id', 'bank_name', 'bank_bic', 'clearing_number',
    'aba_routing', 'allow_out_payment', 'active',
)


class ResPartnerBank(models.Model):
    _inherit = 'res.partner.bank'

    # ------------------------------------------------------------------
    # configuration
    # ------------------------------------------------------------------
    @api.model
    def _bank_alert_stored_group_id(self):
        """Return the configured alert group id, or 0 for "use the default".

        Invalid or stale values (unparsable, group deleted) count as unset.
        """
        icp = self.env['ir.config_parameter'].sudo()
        try:
            group_id = int(icp.get_param(PARAM_GROUP_ID) or 0)
        except (TypeError, ValueError):
            group_id = 0
        if group_id and not self.env['res.groups'].sudo().browse(
                group_id).exists():
            group_id = 0
        return group_id

    @api.model
    def _bank_alert_config(self):
        icp = self.env['ir.config_parameter'].sudo()
        # get_param() returns the default for any falsy stored value, so the
        # enabled flag is stored as the strings 'True'/'False' and read back
        # explicitly (a default-True Boolean can never be switched off through
        # a plain config_parameter= binding).
        try:
            enabled = str2bool(icp.get_param(PARAM_ENABLED, 'True'))
        except ValueError:
            enabled = True
        group_id = self._bank_alert_stored_group_id()
        group = self.env['res.groups'].sudo().browse(group_id) if group_id \
            else self._bank_alert_default_group()
        return {'enabled': enabled, 'group': group}

    @api.model
    def _bank_alert_default_group(self):
        # account is deliberately NOT a dependency (res.partner.bank lives in
        # base): resolve its manager group dynamically when it is installed,
        # else fall back to the Settings administrators.
        group = self.env.ref('account.group_account_manager',
                             raise_if_not_found=False)
        return group or self.env.ref('base.group_system',
                                     raise_if_not_found=False)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @api.model
    def _bank_alert_mask(self, number):
        """Mask an account number to its last 4 characters (``****1234``).

        The full number must never appear in an alert message; values of 4
        characters or fewer are masked entirely.
        """
        compact = ''.join((number or '').split())
        if not compact:
            return _('(none)')
        if len(compact) <= 4:
            return '****'
        # the tail is user input and the finished body is wrapped in Markup:
        # escape it like every other interpolated value
        return '****%s' % html_escape(compact[-4:])

    def _bank_alert_values(self):
        """What an alert compares and shows, under one name on every series."""
        self.ensure_one()

        def value(*names):
            for name in names:
                if name in self._fields:
                    return self[name]
            return False

        bank = value('bank_id')
        return {
            'number': value('account_number', 'acc_number'),
            'holder': value('holder_name', 'acc_holder_name'),
            # Odoo 20 has no bank record anymore, only a bank name
            'bank_id': bank.id if bank else False,
            'bank': bank.name if bank else value('bank_name'),
            'bic': value('bank_bic'),
            'clearing': value('clearing_number'),
            'routing': value('aba_routing'),
            'trusted': value('allow_out_payment'),
            'active': self.active if 'active' in self._fields else True,
            'partner': self.partner_id,
            'company': self.company_id,
        }

    def _bank_alert_snapshot(self):
        return {record.id: record._bank_alert_values() for record in self.sudo()}

    @api.model
    def _bank_alert_describe(self, values):
        parts = [self._bank_alert_mask(values['number'])]
        if values['bank']:
            parts.append(_('bank: %s') % html_escape(values['bank']))
        if values['holder']:
            parts.append(_('holder: %s') % html_escape(values['holder']))
        return ', '.join(parts)

    @api.model
    def _bank_alert_changes(self, old, new):
        def text(value):
            return html_escape(value) if value else _('(none)')

        changes = []
        if old['number'] != new['number']:
            changes.append(_('account number %(old)s -> %(new)s') % {
                'old': self._bank_alert_mask(old['number']),
                'new': self._bank_alert_mask(new['number']),
            })
        if (old['bank_id'], old['bank']) != (new['bank_id'], new['bank']):
            changes.append(_('bank %(old)s -> %(new)s') % {
                'old': text(old['bank']), 'new': text(new['bank'])})
        for key, label in (('bic', _('BIC')),
                           ('clearing', _('clearing number')),
                           ('routing', _('routing number'))):
            if old[key] != new[key]:
                changes.append('%s %s -> %s' % (
                    label, text(old[key]), text(new[key])))
        if old['holder'] != new['holder']:
            changes.append(_('account holder %(old)s -> %(new)s') % {
                'old': text(old['holder']), 'new': text(new['holder'])})
        if old['trusted'] != new['trusted']:
            changes.append(
                _('marked trusted for outgoing payments (Send Money)')
                if new['trusted'] else
                _('marked untrusted for outgoing payments (Send Money)'))
        if old['active'] != new['active']:
            changes.append(_('unarchived') if new['active'] else _('archived'))
        if old['partner'] != new['partner']:
            changes.append(_('moved from partner %(old)s to %(new)s') % {
                'old': html_escape(old['partner'].display_name or ''),
                'new': html_escape(new['partner'].display_name or ''),
            })
        return changes

    @api.model
    def _bank_alert_report(self, before, group):
        """Alert on every difference between ``before`` (see
        ``_bank_alert_snapshot``) and the accounts as they are now."""
        records = self.sudo().browse(list(before))
        existing = records.exists()
        for record in records:
            old = before[record.id]
            if record not in existing:
                body = _('Bank account removed: %(details)s (%(stamp)s)') % {
                    'details': self._bank_alert_describe(old),
                    'stamp': self._bank_alert_stamp(),
                }
                self._bank_alert_safe_post(old['partner'], body, group,
                                           companies=old['company'])
                continue
            new = record._bank_alert_values()
            changes = self._bank_alert_changes(old, new)
            if not changes:
                continue  # e.g. the same value written again
            body = _('Bank account modified (%(masked)s): %(changes)s (%(stamp)s)') % {
                'masked': self._bank_alert_mask(new['number']),
                'changes': '; '.join(changes),
                'stamp': self._bank_alert_stamp(),
            }
            # a repointed account is a red flag for BOTH partners involved
            self._bank_alert_safe_post(
                new['partner'] | old['partner'], body, group,
                companies=old['company'] | new['company'])

    @api.model
    def _bank_alert_stamp(self):
        return _('by %(user)s on %(when)s UTC') % {
            'user': html_escape(self.env.user.name or ''),
            'when': fields.Datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }

    @api.model
    def _bank_alert_notify_partner_ids(self, group, companies=None):
        if not group:
            return []
        # 19.0: user_ids holds only the EXPLICIT members; all_user_ids
        # materializes implied membership, which is what 'users' did on
        # 14.0-18.0 — prefer it when it exists.
        if 'all_user_ids' in group._fields:
            users = group.all_user_ids
        elif 'users' in group._fields:
            users = group.users
        else:
            users = group.user_ids
        # portal users may be members of a group, but bank details are none
        # of their business
        users = users.filtered(lambda u: not u.share)
        if companies:
            # never leak (even masked) bank details across companies: only
            # members allowed into all the record's companies are notified
            users = users.filtered(lambda u: not (companies - u.company_ids))
        return users.partner_id.ids

    @api.model
    def _bank_alert_sender(self):
        """Odoo refuses to post a message for an author without an email
        address, which would lose the alert: fall back to another sender."""
        user = self.env.user
        if user.email:
            return {}
        return {
            'author_id': user.partner_id.id,
            'email_from': (self.env.company.sudo().partner_id.email_formatted
                           if self.env.company.sudo().email else
                           'bank-alert@localhost'),
        }

    def _bank_alert_safe_post(self, partners, body, group, companies=None):
        """Post ``body`` on every partner chatter, never raising.

        An anti-fraud audit must not block the business flow, but a silent
        failure would defeat its purpose: each failed post is logged at ERROR
        level and rolled back to its own savepoint so the bank operation
        itself always goes through.
        """
        notified = False
        # sudo: the alert must not depend on what the author of the change may
        # do on the contact; the author stays the same
        for partner in partners.sudo():
            if not partner or not partner.exists():
                continue
            try:
                with self.env.cr.savepoint():
                    partner.message_post(
                        body=Markup(body),
                        message_type='notification',
                        subtype_xmlid='mail.mt_note',
                        # one change, one notification, even on two chatters
                        partner_ids=[] if notified else
                        self._bank_alert_notify_partner_ids(
                            group, companies=companies),
                        **self._bank_alert_sender())
                notified = True
            except Exception:
                _logger.error(
                    'partner_bank_change_alert: could not post the bank '
                    'account change alert on partner %s; the bank operation '
                    'itself was NOT blocked.', partner.id, exc_info=True)

    # ------------------------------------------------------------------
    # overrides
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        records = super(ResPartnerBank, self).create(vals_list)
        config = self._bank_alert_config()
        if config['enabled']:
            for record in records.sudo():
                values = record._bank_alert_values()
                body = _('Bank account added: %(details)s (%(stamp)s)') % {
                    'details': self._bank_alert_describe(values),
                    'stamp': self._bank_alert_stamp(),
                }
                self._bank_alert_safe_post(
                    values['partner'], body, config['group'],
                    companies=values['company'])
        return records

    def write(self, vals):
        if not any(f in vals for f in TRIGGER_FIELDS):
            return super(ResPartnerBank, self).write(vals)
        config = self._bank_alert_config()
        if not config['enabled']:
            return super(ResPartnerBank, self).write(vals)
        before = self._bank_alert_snapshot()
        result = super(ResPartnerBank, self).write(vals)
        self._bank_alert_report(before, config['group'])
        return result

    def unlink(self):
        config = self._bank_alert_config()
        before = self._bank_alert_snapshot() if config['enabled'] else {}
        result = super(ResPartnerBank, self).unlink()
        # Since Odoo 19 "delete" only archives, which write() has reported:
        # report here what is really gone, and only once it is
        gone = set(before) - set(self.sudo().browse(list(before)).exists().ids)
        self._bank_alert_report(
            {key: before[key] for key in gone}, config['group'])
        return result
