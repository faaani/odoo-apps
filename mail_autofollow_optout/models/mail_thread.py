# -*- coding: utf-8 -*-
# Part of mail_autofollow_optout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import api, models

class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _autofollow_optout_partners(self, partner_ids):
        """Drop partners whose user opted out of automatic following."""
        if not partner_ids:
            return partner_ids
        opted_out = self.env['res.users'].sudo().search([
            ('partner_id', 'in', list(partner_ids)),
            ('no_auto_follow', '=', True),
        ]).mapped('partner_id').ids
        if not opted_out:
            return partner_ids
        return [pid for pid in partner_ids if pid not in opted_out]

    def _autofollow_is_manual(self, partner_ids):
        """A deliberate follow is the user subscribing themselves (the Follow
        button). The other deliberate path — the Add Followers invite wizard —
        sets mail_manual_subscribe in the context itself (see
        mail_wizard_invite.py). Anything else — assignment, creation,
        tracked-field subscription — is automatic and honours the
        preference."""
        if self.env.context.get('mail_autofollow_assigning'):
            return False
        own = self.env.user.partner_id.id
        if not partner_ids or set(partner_ids) != {own}:
            return False
        return not self._autofollow_just_created()

    def _autofollow_just_created(self):
        """Some apps subscribe you right after you create a record (project
        tasks do). Nobody clicks Follow in the same database transaction."""
        if not self or 'create_uid' not in self._fields:
            return False
        self.env.cr.execute("SELECT now() at time zone 'UTC'")
        now = self.env.cr.fetchone()[0]
        return all(
            record.create_uid.id == self.env.uid and record.create_date == now
            for record in self.sudo())

    @api.model_create_multi
    def create(self, vals_list):
        records = super(
            MailThread, self.with_context(mail_autofollow_creating=True)
        ).create(vals_list)
        return records.with_env(self.env)

    def _message_auto_subscribe(self, updated_values, *args, **kwargs):
        # Assignment. Remember the parent records named in the new values.
        relation = self.env['mail.message.subtype']._get_auto_subscription_subtypes(self._name)[4]
        parents = [
            (res_model, updated_values[fname])
            for res_model, fnames in relation.items()
            for fname in fnames if updated_values.get(fname)
        ]
        return super(
            MailThread, self.with_context(mail_autofollow_parents=parents)
        )._message_auto_subscribe(updated_values, *args, **kwargs)

    # Fully signature-agnostic: the parameters of these hooks differ per series
    # (14.0 has channel_ids as its SECOND positional argument), so nothing is
    # ever re-bound by position here.
    def message_subscribe(self, *args, **kwargs):
        partner_ids = args[0] if args else kwargs.get('partner_ids')
        record = self
        if self._autofollow_is_manual(partner_ids):
            record = self.with_context(mail_manual_subscribe=True)
        return super(MailThread, record).message_subscribe(*args, **kwargs)

    def _message_subscribe(self, *args, **kwargs):
        if self.env.context.get('mail_manual_subscribe'):
            return super(MailThread, self)._message_subscribe(*args, **kwargs)
        partner_ids = args[0] if args else kwargs.get('partner_ids')
        if partner_ids:
            kept = self._autofollow_optout_partners(partner_ids)
            # Changing the notification types of an existing follower (the
            # pencil next to a follower) is not a new follow.
            kept = list(kept) + [
                pid for pid in partner_ids
                if pid not in kept and self and all(
                    pid in record.sudo().message_follower_ids.mapped('partner_id').ids
                    for record in self)
            ]
            if args:
                args = (kept,) + args[1:]
            else:
                kwargs = dict(kwargs, partner_ids=kept)
        return super(MailThread, self)._message_subscribe(*args, **kwargs)
