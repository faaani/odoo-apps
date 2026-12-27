# Sale Line Description on Delivery

What you typed on the order is what the warehouse sees.

Engraving texts, packing notes, customer references — you write them on the sale order line, and then the transfer and the delivery slip can leave it out. This module copies the text you typed onto the stock moves when the order is confirmed.

* **Zero configuration** — install it and every newly confirmed order does the right thing.
* **No duplicated product names** — only the text under the product name is added; language-aware matching for multi-language databases.
* **Standard behavior preserved** — lines whose description is just the product name are left untouched.
* **Product instructions stay** — the product's own delivery or internal transfer instructions are kept above your text.
* **Every step** — pick, pack and ship each carry the text, and so do backorders.
* **Prints on the delivery slip** — uses Odoo's own picking-description field, so every report that shows it benefits.

## Installation
1. Open Apps, remove the default "Apps" filter if needed, and search for Sale Line Description on Delivery.
2. Click Install. Only the standard `sale_stock` module is required.

## Configuration
1. None — the module is active for every sale order confirmed after installation.
2. Optional kill switch (technical): set the System Parameter `sale_line_description_delivery.enabled` to `False` (Settings &rarr; Technical &rarr; System Parameters) to restore standard behavior without uninstalling.

## Usage
1. On a sale order line, write your text under the product name in the description — engraving text, packing instructions, references.
2. Confirm the order: the transfer's moves now carry that text as their picking description.
3. Print the Delivery Slip — the text appears under the product, exactly as typed.

## Notes
* The text is copied when the order is confirmed. Editing it later does not change the moves already created; a quantity you add afterwards gets the new text, on its own line.
* Transfers that already exist when you install or update are not rewritten.
* Lines whose description is just the product name are left alone.
* Deliveries that a vendor ships directly to your customer (dropshipping) are not covered.
* Automated tests run on 17.0 to 20.0.

Free, LGPL-3, Odoo 14.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
