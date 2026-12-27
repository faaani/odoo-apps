# -*- coding: utf-8 -*-
# Part of orphan_attachment_cleaner. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

GONE = 999999999


@tagged('post_install', '-at_install')
class TestOrphanCleanup(TransactionCase):

    def _file(self, name, res_model='res.partner', res_id=GONE, old=True, **vals):
        attachment = self.env['ir.attachment'].create(dict(
            vals, name=name, raw=name.encode(),
            res_model=res_model, res_id=res_id))
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:
            attachment.flush()
        if old:
            self.env.cr.execute(
                "UPDATE ir_attachment SET create_date = create_date - interval '30 days', "
                "write_date = write_date - interval '30 days' WHERE id = %s", [attachment.id])
        return attachment

    def _scan(self):
        action = self.env['orphan.attachment.scan'].action_open()
        return self.env['orphan.attachment.scan'].browse(action['res_id'])

    def _listed(self, scan):
        return set(scan.sudo().line_ids.mapped('attachment_ids').ids)

    def _clean(self, scan):
        scan.confirmed = True
        return scan.action_cleanup()

    def test_only_true_orphans_are_deleted(self):
        orphan = self._file('orphan')
        archived = self.env['res.partner'].create({'name': 'Archived', 'active': False})
        keep = {
            'archived record': self._file('archived', res_id=archived.id),
            'binary field': self._file('field', res_field='image_1920'),
            'no model': self._file('free', res_model=False, res_id=0),
            'not saved yet': self._file('draft', res_id=0),
            'web asset': self._file('asset', res_model='ir.ui.view'),
            'public': self._file('public', public=True),
            'shared by link': self._file('token', access_token='abc'),
            'served at a url': self._file('served', url='/theme/custom.scss'),
            'recent': self._file('recent', old=False),
        }
        for how in ('image', 'many2one', 'setting'):
            keep[how] = self._file(how)
        self.env['res.partner'].create({
            'name': 'Page', 'comment': '<img src="/web/image/%s-ab/x.png">' % keep['image'].id})
        self.env.cr.execute("CREATE TABLE oac_test_link (att_id integer REFERENCES ir_attachment(id))")
        self.env.cr.execute("INSERT INTO oac_test_link VALUES (%s)", [keep['many2one'].id])
        self.env.cr.execute("INSERT INTO ir_config_parameter (key, value) VALUES ('oac.test', %s)",
                            [str(keep['setting'].id)])
        scan = self._scan()
        listed = self._listed(scan)
        self.assertIn(orphan.id, listed)
        for why, attachment in keep.items():
            self.assertNotIn(attachment.id, listed, why)
        self._clean(scan)
        self.assertFalse(orphan.exists())
        for why, attachment in keep.items():
            self.assertTrue(attachment.exists(), why)

    def test_model_that_is_only_not_loaded_is_kept(self):
        attachment = self._file('rate', res_model='res.currency.rate')
        models = self.env.registry.models
        model = models.pop('res.currency.rate')
        try:
            listed = self._listed(self._scan())
        finally:
            models['res.currency.rate'] = model
        self.assertNotIn(attachment.id, listed)

    def test_removed_model_is_listed_but_not_ticked(self):
        attachment = self._file('gone')
        self.env.cr.execute("UPDATE ir_attachment SET res_model = 'x.removed.model' WHERE id = %s",
                            [attachment.id])
        scan = self._scan()
        line = scan.line_ids.filtered(lambda l: l.res_model == 'x.removed.model')
        self.assertEqual(line.reason, 'missing_model')
        self.assertFalse(line.to_clean)
        scan.line_ids.write({'to_clean': False})
        line.to_clean = True
        self._clean(scan)
        self.assertFalse(attachment.exists())

    def test_file_used_after_the_scan_is_kept(self):
        attachment = self._file('late')
        scan = self._scan()
        self.assertIn(attachment.id, self._listed(scan))
        self.env['res.partner'].create({
            'name': 'Late', 'comment': '<a href="/web/content/%s">file</a>' % attachment.id})
        scan.line_ids.write({'to_clean': True})
        try:
            self._clean(scan)
        except UserError:
            pass
        self.assertTrue(attachment.exists())

    def test_only_settings_administrators_delete(self):
        attachment = self._file('guarded')
        manager = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Manager', 'login': 'oac_manager'})
        self.env.ref('base.group_erp_manager').write(
            {'user_ids' if 'user_ids' in self.env['res.groups']._fields else 'users': [(4, manager.id)]})
        env_scan = self.env['orphan.attachment.scan'].with_user(manager)
        scan = env_scan.browse(env_scan.action_open()['res_id'])
        scan.confirmed = True
        with self.assertRaises(AccessError):
            scan.action_cleanup()
        self.assertTrue(attachment.exists())
