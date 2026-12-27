# Archive Audit Trail

"Where did that customer go?" Archiving hides a record from everyone in one click, and Odoo keeps no trace of who did it. This module posts a short note in the record's chatter every time it is archived or restored — the user and the moment.

## Installation
1. Open Apps, search for Archive Audit Trail and click Install.
2. Only the standard mail module is required.

## Configuration
1. None. Logging starts immediately.
2. To pause it, set the System Parameter archive_audit_trail.enabled to False.

## Usage
1. Archive any record (customer, product, employee) from the Action menu or its form.
2. Open the record and read its chatter: a note names who archived it and when.
3. Restoring the record logs a matching note, so the full history stays in one place.

## Notes
The same code on every supported series (14.0 – 20.0).
Custom models that use x_active are covered too. Users without an email address are logged like everyone else.

Free, LGPL-3, Odoo 14.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
