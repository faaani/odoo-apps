# -*- coding: utf-8 -*-
# Part of partner_private_address_type. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

# context marker of the post install hook
SETUP = object()


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Odoo 17.0 removed the 'private' value that existed through 16.0.
    # 'set default' keeps uninstall safe: any leftover row falls back to
    # 'contact' if the uninstall hook could not run.
    type = fields.Selection(
        selection_add=[('private', 'Private Address')],
        ondelete={'private': 'set default'},
    )

    def _private_address_allowed(self):
        """False only for an internal user without the right to see private
        addresses. Portal and public users keep Odoo's own behaviour."""
        user = self.env.user
        return (self.env.uid == SUPERUSER_ID
                or not user.has_group('base.group_user')
                or user.has_group('partner_private_address_type.group_private_address'))

    @api.depends('type')
    @api.depends_context('uid')
    def _compute_display_name(self):
        """Odoo reads the name of a linked contact with superuser rights, so
        record rules alone would still show the name (and, on address fields,
        the whole address) of a private address. Hide both."""
        super()._compute_display_name()
        if self._private_address_allowed():
            return
        for partner in self:
            if partner.sudo().type == 'private':
                partner.display_name = _('Private Address')

    def _handle_first_contact_creation(self):
        """Odoo copies the address of a company's first contact to a company
        that has none. A private address must never be copied there."""
        if self.sudo().type == 'private':
            return
        return super()._handle_first_contact_creation()

    @api.constrains('type', 'parent_id')
    def _check_private_address_links(self):
        """Odoo copies the address of a parent to its contacts and shows the
        parent's name on them, so nothing visible may hang under a private
        address."""
        # Odoo 19+ runs constraints with sudo: decide by user, never by su. The
        # install marker is an object, which no RPC call can send.
        if self.env.context.get('private_address_setup') is SETUP:
            return
        for partner in self:
            if partner.type == 'private':
                if not self._private_address_allowed():
                    raise AccessError(_(
                        'You are not allowed to set the Private Address type.'))
                if self.sudo().with_context(active_test=False).search_count([
                        ('parent_id', '=', partner.id), ('type', '!=', 'private')]):
                    raise ValidationError(_(
                        'A contact with contacts below it can only be a Private '
                        'Address when those contacts are private too.'))
            elif partner.sudo().parent_id.type == 'private':
                raise ValidationError(_(
                    'A contact placed under a Private Address must have the '
                    'Private Address type too.'))

    @api.constrains('type')
    def _check_private_type_not_linked_to_user(self):
        """A user hidden from themselves cannot log in or use their profile:
        never allow the Private Address type on a partner that is linked to
        an active user."""
        for partner in self:
            if partner.type == 'private' and partner.sudo().user_ids:
                raise ValidationError(_(
                    'Contact "%s" is linked to an active user and cannot use '
                    'the Private Address type. Hiding a user\'s own contact '
                    'record would break their login and profile.'
                ) % partner.sudo().display_name)
