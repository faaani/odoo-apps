# Field Rules by Group

Make any field read-only, invisible or required per user group - no Studio, no
custom code.

Every Odoo project hits the same requests: "this field must be read-only for
regular users", "tidy this form for that team", "make the reference mandatory
for accounting". Out of the box that means editing XML views or paying for
Studio. This module adds a simple rule table instead: pick a model, pick a
field, pick the user groups, tick the restriction. Done.

## Features

- **Read-only, invisible or required** - per field, per user group.
- **Server-enforced read-only** - API writes, creates and imports
  by a restricted user are refused too.
- **Works on any model** - standard or custom, including models added by other
  apps.
- **Empty groups = everyone** - leave the group list empty to apply a rule to
  all users.
- **Administrators stay safe** - rules never apply to system administrators unless a rule explicitly opts in, and the rules themselves can never be restricted, so a wrong rule can always be removed.
- **No slower reading** - reading records runs no extra database query once the rules are cached.
- **Zero setup cost** - depends on `base` only; uninstall and every screen is
  back to normal.

## Installation

1. Install the module from the Apps menu.
2. No other module is required; it only depends on `base`.

## Configuration

1. Enable developer mode (Settings > General Settings > Developer Tools).
2. Open **Settings > Technical > Field Rules**.
3. Create a rule: choose the model, the field and the user groups, then tick
   Read-Only, Invisible or Required.
4. Leave User Groups empty to apply the rule to every user.
5. Tick "Apply to System Administrators" only if the rule must cover admins.

## Usage

1. A user in one of the rule's groups opens a form, list or kanban: the field shows up
   read-only, hidden or required, exactly as configured.
2. If a restricted user tries to write a read-only field through the API,
   the server refuses with a clear message naming the field and the rule.
3. Archive a rule to suspend it, delete it to remove it - the server applies it at once,
   screens after the user reloads the page.

## Honest limitations

- **Read-only is protected** - against editing on forms, lists and kanban cards, and on the server against API writes and creates, import, Duplicate with another value, default values passed or saved by the user, translating the field, and writing the attachment behind a file or image field. Duplicate still copies the value of the original.
- **Read-only does not stop** - writes that Odoo makes through sudo (for example a user editing their own preferences), or a change made from the other side of a relation (editing a contact's parent changes the parent's contact list).
- **Read-only can stop buttons and automatic values** - the server refuses any change made in the restricted user's name, so a read-only status also blocks the button that changes it, and a number the app fills in itself (a sequence, for example) can block creating the record. Do not lock such fields.
- **Invisible does not protect data** - the value can still be read through the API, export, search, filters, group by, reports and the message history.
- **Views covered** - form, list and kanban, including lists and forms inside another form. Search, pivot, graph, calendar and activity views are not changed. A kanban card that prints a value as plain text, not as a field, still shows it.
- **Required** - is checked by forms and editable lists only, not by the server.
- **No conditions** such as "only when state is draft", and no rules on wizards in this version.
- **Reload after a change** - Odoo keeps screens in the browser, so after a rule changes a user may need to reload the page, sometimes twice.
- Deleting a group archives the rules that had no other group.

## Support

Questions or suggestions: f.ashraf.dev1@gmail.com

License: LGPL-3
