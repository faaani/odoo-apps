# -*- coding: utf-8 -*-
from . import models


def uninstall_hook(cr, registry):
    cr.execute('DROP VIEW IF EXISTS user_group_audit_report_group_rel')
