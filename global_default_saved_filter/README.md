# Global Default Saved Filter

Odoo's favorites menu makes **Use by default** and **Share with all users**
mutually exclusive, so the usual advice is to duplicate the same filter for
every single user. This module adds a **Default for All Users** flag on shared
filters instead. Free, LGPL-3, Odoo 14.0 – 20.0.

## Installation
1. Install from **Apps** (search "Global Default Saved Filter").
2. Standard `base` and `web` only.

## Configuration
None. The flag appears on shared filters right after installation.

## Usage
1. Save a filter as usual with **Share with all users** ticked (favorites menu).
2. Enable developer mode and open **Settings → Technical → User-defined Filters**
  , pick your shared filter and tick
   **Default for All Users**. The flag is hidden on personal filters.
3. Every internal user who has not set a personal default now opens that view with the
   filter already applied. A user's own default always wins over the global one.
4. Untick the flag to go back to standard behavior; nothing is left behind.

## Notes
- One global default per model and menu: flagging another one demotes the first.
  A default made for one menu wins there over a default for all menus.
- Only users with **Access Rights** administration can tick the flag, or change
  or delete a filter that has it.
- A default that would fail (removed field, broken domain, field the user may not
  read) is not applied, and a warning is written to the server log.
- An existing shared filter that a technical user already marked default in the
  database keeps working — this module never overrides it.
- 19.0 stores filter sharing in `user_ids` (many2many) instead of `user_id`;
  the module handles both automatically.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
