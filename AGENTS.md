# Agent instructions

This repository is **fbr_integration**, ParaLogic's app that reports sales tax invoices to Pakistan's Federal Board of
Revenue (FBR) through FBR POS and FBR Digital Invoicing. It runs on ParaLogic's forks of
[Frappe](https://github.com/ParaLogicTech/frappe) and [ERPNext](https://github.com/ParaLogicTech/erpnext), not on
stock Frappe or ERPNext. Those forks differ from upstream, and ERPNext's in particular has diverged a lot.
Documentation for stock ERPNext, and your own knowledge of it, often doesn't match: read the code of the apps on this
bench.

## Where it sits

frappe fork → crm → ERPNext fork → **fbr_integration**. Dependencies point downward: fbr_integration may use erpnext,
crm and frappe, never an app above it. Client print formats use its QR code helper and FBR invoice number fields.

## Layout

- `fbr_integration/fbr_integration/fbr_pos_integration.py` and `fbr_di_integration.py`: one module per FBR system.
  Each has the Sales Invoice `doc_events` (validate, on submit, before cancel), the request to FBR, the hourly job
  that retries invoices without an FBR number (never one FBR may have registered), and the whitelisted method behind
  the invoice's *Post …* button.
- `fbr_integration/fbr_integration/fbr_status.py`: the posting status shown on the invoice, from its Integration Requests.
- `fbr_integration/fbr_integration/doctype/`: FBR POS Settings and FBR Digital Invoicing Settings (singles), their
  invoice item child tables, and FBR UOM.
- Sales Invoice fields are not fixtures. Each settings DocType creates them in code (`custom_fields_map`) when the
  integration is enabled, and removes them when it is disabled, if no submitted invoice uses them. Change them there,
  plus a patch (`resetup_fbr_*_fields`) for sites that already have them.
- `fixtures/custom_field.json`: the fields on UOM, Customs Tariff Number and Item Tax Template, listed by name in the
  `fixtures` filter in `hooks.py`.
- `overrides/`: hooks into erpnext (flat layout). erpnext's fork provides the `transaction_controller_init`,
  `get_item_tax_template_details` and `additional_sales_invoice_no_fields` hooks it uses.
- `utils.py`: request logging (Integration Request), the invoice QR code, and the dashboard override.

## Rules for changes

- **Never send requests to FBR's live services while developing or testing.** Use the Digital Invoicing sandbox
  (*Use Sandbox*) and a local or mock FBR POS service. A live posting creates a real tax record.
- **Keep both switches.** An integration only runs when the site config allows it (`enable_fbr_pos`,
  `enable_fbr_di`) and its settings enable it.
- **Posted invoices stay final.** An invoice with an FBR number can't be cancelled; corrections go through a credit
  note. Don't loosen that outside developer mode.
- **Branch** from `version-15` and target `version-15` in pull requests.
- **Style**: tabs, double quotes. ruff `check --fix` and ESLint (with ESLint Stylistic) fix `.py` and `.js` files but
  don't reformat them. Run `pre-commit install` once per checkout. Code conventions (comments, names, rounding, form
  scripts, …) follow [erpnext's `AGENTS.md`](https://github.com/ParaLogicTech/erpnext/blob/version-15/AGENTS.md#conventions).
- **Whitelisted methods** are for desk users (`desk_only_whitelist` in `hooks.py`).
- **Tests** go in `fbr_integration/tests/`. Extend `FBRTestCase` (`utils.py` there), which simulates FBR's replies and
  lets no request through: tests never contact FBR, its sandbox included. The Digital Invoicing replies follow FBR's
  real format, the FBR POS ones only what the code reads. Run them with
  `bench --site <test-site> run-tests --app fbr_integration` on a site with only this app and the apps it needs, never
  on a copy of a client's site.
- **Patches** go in `fbr_integration/patches.txt` and must be idempotent. Keep old patches.
- **DocType changes**: save through the Desk or `bench console` in developer mode, which exports the JSON. Don't
  hand-edit DocType JSON.
- **Commit messages** follow Conventional Commits (`fix: …`, `feat: …`, `docs: …`), one subject line. So do pull
  request titles: `feat` makes the next release a minor one, anything else a patch.
- **Release notes**: a pull request users will notice fills in the template's "Release notes" section with one short
  sentence for System Managers on what they'll notice, no code names. Leave it empty for tests, CI and refactors.
  Outside a release pull request, don't edit `__version__` or `fbr_integration/change_log/`: the Prepare Release
  workflow writes them (see README "Releases").
- **No customer details**: don't name clients or quote client data (NTNs, invoice numbers, tokens) in code,
  comments, commits or pull requests. Describe cases generically.
