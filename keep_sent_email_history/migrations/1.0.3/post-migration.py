# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Apply the 1.0.3 rules to mails that were kept by older versions."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    mails = env['mail.mail'].search([('kept_by_history', '=', True)])
    # nothing is deleted: only the login token goes, and never from a mail that
    # may still be sent
    mails.filtered(lambda m: m.state not in ('outgoing', 'exception'))._keep_history_remove_tokens()
    mails._keep_history_hide_from_chatter()
