# -*- coding: utf-8 -*-
# Part of data_export_audit_log. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo import models

_logger = logging.getLogger(__name__)

# storage cap for the exported-fields string (SPEC: ~2000 chars)
FIELD_LIST_MAX_CHARS = 2000


class Base(models.AbstractModel):
    _inherit = 'base'

    def export_data(self, fields_to_export):
        """Run the standard export, then record it.

        The web export controller does NOT call this once per user export:
        grouped list exports call it once per leaf group, and large flat
        exports call it once per batch on newer series. The hook therefore
        only ACCUMULATES per (user, model) and the log row is written before
        the commit, so one user export is one row with the real total.
        """
        result = super(Base, self).export_data(fields_to_export)
        self._audit_log_export(fields_to_export)
        return result

    def _audit_log_export(self, fields_to_export):
        """Queue this export chunk for audit logging. Never raises."""
        # 'not in env': module being uninstalled / registry rebuilding
        if not self or 'export.audit.log' not in self.env:
            return
        try:
            self.env['export.audit.log']._audit_queue(
                self._name, len(self),
                self._audit_format_field_list(fields_to_export))
        except Exception:
            _logger.warning(
                "data_export_audit_log: could not record export of %s "
                "(%d records) by uid %s; the export itself proceeds",
                self._name, len(self), self.env.uid, exc_info=True)

    def _audit_format_field_list(self, fields_to_export):
        """Normalise the raw field argument into a capped display string."""
        paths = list(fields_to_export or [])
        # 19.0 grouped exports prepend a '.id' column the user never picked
        if paths and paths[0] == '.id':
            paths = paths[1:]
        parts = []
        for path in paths:
            # export_data also accepts pre-split path lists
            if isinstance(path, (list, tuple)):
                parts.append('/'.join(str(p) for p in path))
            else:
                parts.append(str(path))
        field_list = ', '.join(parts)
        if len(field_list) > FIELD_LIST_MAX_CHARS:
            field_list = field_list[:FIELD_LIST_MAX_CHARS - 3] + '...'
        return field_list
