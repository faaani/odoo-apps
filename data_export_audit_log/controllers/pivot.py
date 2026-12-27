# -*- coding: utf-8 -*-
# Part of data_export_audit_log. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.web.controllers.pivot import TableExporter

_logger = logging.getLogger(__name__)


def _read_write(*args):
    # a function, not False: Odoo warns when a route that is read-only in the
    # parent is redeclared read-write with a plain value
    return False


class ExportAuditPivot(TableExporter):
    """The pivot view's "Download xlsx" does not go through export_data."""

    # the standard route is read-only since 18.0: the log row must be written
    @http.route(readonly=_read_write)
    def export_xlsx(self, data, **kw):
        response = super(ExportAuditPivot, self).export_xlsx(data, **kw)
        try:
            if hasattr(data, 'seek'):  # uploaded file, already read once
                data.seek(0)
                table = json.load(data)
            else:
                table = json.loads(data)
            if table.get('model') in request.env:
                # only the measure names: titles of rows and columns are data
                measures = []
                for header in table.get('measure_headers') or []:
                    title = str(header.get('title'))
                    if title not in measures:
                        measures.append(title)
                field_list = request.env['base']._audit_format_field_list(measures)
                # aggregated figures: there is no number of records
                request.env['export.audit.log']._audit_queue(
                    table['model'], 0, 'Pivot table: ' + field_list)
        except Exception:
            _logger.warning(
                "data_export_audit_log: could not record a pivot download by "
                "uid %s; the download itself proceeds", request.env.uid,
                exc_info=True)
        return response
