# -*- coding: utf-8 -*-
from collections import deque

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from .. import uninstall_hook

EN, FR = 'en_US', 'fr_FR'


@tagged('post_install', '-at_install')
class TestFieldHelp(TransactionCase):

    def setUp(self):
        super(TestFieldHelp, self).setUp()
        self.env['res.lang']._activate_lang(FR)
        self.admin = self.env.ref('base.user_admin')
        self.field = self.env['ir.model.fields'].search(
            [('model', '=', 'res.partner'), ('name', '=', 'function')])
        self.shipped = {lang: self._shown(lang) for lang in (EN, FR)}

    def _shown(self, lang, model='res.partner', name='function'):
        """Label and tooltip as a user of this language gets them in a form."""
        info = self.env[model].with_context(lang=lang).fields_get([name], ['string', 'help'])[name]
        return info['string'], info.get('help') or ''

    def _edit(self, lang, label, tooltip):
        self.field.with_user(self.admin).with_context(lang=lang).write(
            {'field_description': label, 'help': tooltip})

    def _edit_both(self):
        self._edit(EN, 'Job Role', 'What the person does.')
        self._edit(FR, 'Poste occupé', 'Ce que fait la personne.')

    def _update_module(self):
        """What an update of the module owning the field does to its texts."""
        registry = self.env.registry
        registry._post_init_queue = deque()  # only exists while modules load
        try:
            self.env['ir.model.fields']._reflect_fields(['res.partner'])
            while registry._post_init_queue:
                registry._post_init_queue.popleft()()
        finally:
            del registry._post_init_queue
        self.field.invalidate_recordset() if hasattr(self.field, 'invalidate_recordset') \
            else self.field.invalidate_cache()
        self.field._fhe_clear_caches()
        self.env['field.help.customization']._fhe_reapply_after_update()

    def _assert_shipped(self):
        for lang in (EN, FR):
            self.assertEqual(self._shown(lang), self.shipped[lang], lang)

    def test_shown_in_the_language_edited(self):
        self._edit(FR, 'Poste occupé', 'Ce que fait la personne.')
        self.assertEqual(self._shown(FR), ('Poste occupé', 'Ce que fait la personne.'))
        self.assertEqual(self._shown(EN), self.shipped[EN])
        self._edit(EN, 'Job Role', 'What the person does.')
        self.assertEqual(self._shown(EN), ('Job Role', 'What the person does.'))
        self.assertEqual(self._shown(FR), ('Poste occupé', 'Ce que fait la personne.'))

    def test_survives_update_of_the_owning_module(self):
        self._edit_both()
        self._update_module()
        self.assertEqual(self._shown(EN), ('Job Role', 'What the person does.'))
        self.assertEqual(self._shown(FR), ('Poste occupé', 'Ce que fait la personne.'))
        self.field.with_user(self.admin).action_fhe_reset()
        self._assert_shipped()

    def test_reset_gives_what_the_new_version_ships(self):
        self._edit(EN, 'Job Role', 'What the person does.')
        python_field = self.env['res.partner']._fields['function']
        self.patch(python_field, 'string', 'Position held')
        self._update_module()
        self.assertEqual(self._shown(EN), ('Job Role', 'What the person does.'))
        self.field.with_user(self.admin).action_fhe_reset()
        self.assertEqual(self._shown(EN)[0], 'Position held')

    def test_reset_of_a_language_that_showed_the_english_change(self):
        self._edit(EN, 'Job Role', 'What the person does.')
        self._edit(FR, 'Poste occupé', 'Ce que fait la personne.')
        self.field.with_user(self.admin).action_fhe_reset()
        self.assertFalse(self.field.fhe_customization_ids)
        self._assert_shipped()

    def test_translation_popup_is_recorded(self):
        if not hasattr(self.field, 'update_field_translations'):
            return  # 14.0 and 15.0 translate in ir.translation itself
        self.field.with_user(self.admin).update_field_translations(
            'field_description', {EN: 'Job Role', FR: 'Poste occupé'})
        self.assertEqual(sorted(self.field.fhe_customization_ids.mapped('lang')), [EN, FR])
        self.field.with_user(self.admin).action_fhe_reset()
        self._assert_shipped()

    def test_uninstall_restores_even_a_deactivated_language(self):
        self._edit_both()
        french = self.env['res.lang'].with_context(active_test=False).search([('code', '=', FR)])
        french.active = False
        if uninstall_hook.__code__.co_argcount == 1:
            uninstall_hook(self.env)
        else:
            uninstall_hook(self.env.cr, self.env.registry)
        self.assertFalse(self.env['field.help.customization'].search([]))
        self.assertFalse(french.active)
        french.active = True
        self.field._fhe_clear_caches()
        self._assert_shipped()

    def test_only_settings_administrators(self):
        self._edit(EN, 'Job Role', 'What the person does.')
        entry = self.field.fhe_customization_ids
        employee = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Plain Employee', 'login': 'fhe_employee'})
        field = self.field.with_user(employee)
        attempts = [
            lambda: field.write({'help': 'mine'}),
            lambda: field.action_fhe_reset(),
            lambda: entry.with_user(employee).action_reset(),
            lambda: entry.with_user(employee).action_reapply(),
            lambda: entry.with_user(employee).read(['custom_help']),
        ]
        if hasattr(field, 'update_field_translations'):
            attempts.append(lambda: field.update_field_translations('help', {EN: 'mine'}))
        for attempt in attempts:
            with self.assertRaises(AccessError):
                attempt()
        self.assertEqual(self._shown(EN), ('Job Role', 'What the person does.'))

    def test_borrowed_field_is_refused(self):
        borrowed = self.env['ir.model.fields'].search(
            [('model', '=', 'res.users'), ('name', '=', 'function')])
        with self.assertRaises(UserError):
            borrowed.with_user(self.admin).write({'field_description': 'Never shown'})
