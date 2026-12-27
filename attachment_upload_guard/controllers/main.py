# -*- coding: utf-8 -*-
# Part of attachment_upload_guard. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

try:
    from odoo.addons.web.controllers.binary import Binary
except ImportError:  # 14.0 and 15.0
    from odoo.addons.web.controllers.main import Binary


class UploadGuardBinary(Binary):

    @http.route()
    def upload_attachment(self, model, id, ufile, **kwargs):
        # the standard route replaces every error with "Something horrible
        # happened", so refuse here, where the reason can still be shown
        try:
            for upload in request.httprequest.files.getlist('ufile'):
                size = upload.seek(0, 2)
                size = upload.tell() if size is None else size
                upload.seek(0)
                request.env['ir.attachment']._upload_guard_check(
                    {'name': upload.filename, 'res_model': model}, size=size)
        except UserError as error:
            result = json.dumps([{'error': error.args[0]}])
            callback = kwargs.get('callback')
            if not callback:
                return result
            return """<script language="javascript" type="text/javascript">
                        var win = window.top.window;
                        win.jQuery(win).trigger(%s, %s);
                    </script>""" % (json.dumps(callback.replace('<', '')),
                                    result.replace('<', '\\u003c'))
        return super(UploadGuardBinary, self).upload_attachment(model, id, ufile, **kwargs)
