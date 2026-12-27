# -*- coding: utf-8 -*-
# Part of attachment_upload_guard. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json

from odoo import models
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _handle_error(cls, exception):
        # the chatter and Discuss only show a reason that comes back as JSON,
        # any other failure of their upload route reads "Server error"
        if getattr(exception, 'upload_refused', False) and request.httprequest.path == '/mail/attachment/upload':
            return request.make_response(
                json.dumps({'error': exception.args[0]}),
                headers=[('Content-Type', 'application/json')])
        return super(IrHttp, cls)._handle_error(exception)
