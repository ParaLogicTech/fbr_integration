<div align="center">
	<h1>FBR Integration</h1>
	<h3>Pakistan FBR POS and Digital Invoicing for ParaLogic's ERPNext</h3>
</div>

<div align="center">
	<a target="_blank" href="#license" title="License: GPL v3"><img src="https://img.shields.io/badge/License-GPLv3-success.svg"></a>
	<a target="_blank" href="https://www.python.org/downloads/" title="Python version"><img src="https://img.shields.io/badge/python-%3E=_3.11-success.svg"></a>
	<a href="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/server-tests.yml"><img src="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/server-tests.yml/badge.svg?branch=version-15"></a>
	<a href="https://codecov.io/gh/ParaLogicTech/fbr_integration"><img src="https://codecov.io/gh/ParaLogicTech/fbr_integration/branch/version-15/graph/badge.svg"></a>
	<a href="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/linters.yml"><img src="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/linters.yml/badge.svg"></a>
	<a href="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/codeql.yml"><img src="https://github.com/ParaLogicTech/fbr_integration/actions/workflows/codeql.yml/badge.svg?branch=version-15"></a>
</div>

FBR Integration (app name `fbr_integration`) reports sales tax invoices to Pakistan's Federal Board of Revenue (FBR).
It supports both of FBR's systems: **FBR POS**, for retailers that report each sale through FBR's POS service, and
**FBR Digital Invoicing**, which sends invoices to FBR's gateway. A site can use either or both.

It runs on [ParaLogic's ERPNext fork](https://github.com/ParaLogicTech/erpnext) and works on Sales Invoices that have
*Is Tax Invoice* ticked.

## Features

- **FBR POS**: when a tax invoice is submitted, it is posted to the FBR POS service and gets its FBR POS invoice
  number. If the service can't be reached, the invoice can still be submitted (an option in FBR POS Settings): the
  posting is retried in the background every hour, or from the invoice with *Post FBR POS Invoice*.
- **FBR Digital Invoicing**: invoices are posted to FBR's Digital Invoicing gateway, or to its sandbox while testing.
  - **Real-time or manual**: in real-time mode, invoices are posted in the background right after submission, and
    any that fail are retried every hour. Otherwise they are posted from the invoice with *Post FBR Digital Invoice*,
    which can be restricted to one role.
  - **Validation**: an invoice can be validated with FBR before it is submitted. Real-time mode always does this.
  - **Control**: a starting date (earlier invoices aren't posted), pausing all posting, and merging invoice lines
    that share an HS code.
  - Returns aren't posted.
- **Tax details per line**: the HS code comes from the item's Customs Tariff Number, and the sales tax type and SRO
  schedule and serial numbers from its Item Tax Template. Lines with tax on the retail price are reported as third
  schedule goods.
- **Posting status**: a submitted invoice shows at the top whether it's posted, waiting or rejected, with FBR's reason,
  or got no clear answer and has to be checked with FBR. The hourly retry leaves those out, since FBR may have
  registered them. Posting one again from the invoice asks to confirm that you've checked with FBR.
- **Records**: every request to FBR is logged as an Integration Request, linked from the invoice's dashboard. Once an
  invoice has an FBR number it can't be cancelled; make a credit note instead.
- **Print formats**: `fbr_integration.fbr_integration.utils.get_invoice_qrcode_svg` returns the QR code of an FBR
  invoice number as SVG, for printing on the invoice.

## Setup

1. **Enable it for the site.** Each integration must first be allowed in the site config, so it can't be switched on
   by accident on a site that shouldn't report to FBR:

   ```bash
   bench --site <site> set-config enable_fbr_pos 1
   bench --site <site> set-config enable_fbr_di 1
   ```
2. **Turn it on in its settings.**
   - *FBR POS Settings*: the URL of the FBR POS service (*Post Invoice Data URL*), its authorization token, and the
     default POS ID.
   - *FBR Digital Invoicing Settings*: the security token from FBR, sandbox or live, real-time posting, and the other
     options above.

   Ticking *Enable* adds the FBR fields and an FBR tab to Sales Invoice. Unticking it removes them again, unless
   submitted invoices already use them. Only *System Manager* and *Accounts Manager* can open the two settings.
3. **Set up the master data** below.
4. **Mark invoices.** Only Sales Invoices with *Is Tax Invoice* ticked are reported, and only if they carry sales tax
   (or, for Digital Invoicing, have zero-rated or exempt lines).

### Master data

**Company**
- *Sales Tax Account*: required. The sales tax on each line is read from this account in the invoice's taxes.
- *Further Tax Account*, and for Digital Invoicing *Extra Tax Account*: set them if you charge those taxes.
- *Tax ID*: the company's NTN, sent to Digital Invoicing as the seller.
- The company address's *State* is the seller's province for Digital Invoicing.

**Customers**
- *Tax ID* (NTN), *CNIC* and *STRN*. They are copied to the invoice and sent as the buyer's details. For Digital
  Invoicing, a customer with an STRN is a registered buyer, one without is unregistered.
- The customer address's *State* is the buyer's province for Digital Invoicing.

Use the province names FBR expects in the *State* of company and customer addresses.

**Items and HS codes**
- The HS code (FBR POS calls it the PCT code) is the item's *Customs Tariff Number*. If the item has none, it comes
  from its Item Group, then from the Item Default Rules.
- On each Customs Tariff Number, *FBR Qty and UOM* chooses the quantity reported for Digital Invoicing: the
  transaction, stock or contents quantity, the net or gross weight, or a conversion to the UOM in *Convert to UOM
  for FBR Digital Invoicing*. Conversions use the item's UOM conversion factors.
- Digital Invoicing warns about lines without an HS code. With validation on submit, they stop the submission.

**UOMs** (Digital Invoicing)
- Create an *FBR UOM* for each of FBR's units, with its name and FBR's UOM ID.
- Link each UOM you sell in to one in its *FBR UOM* field. A UOM without one is reported as "Numbers, pieces, units".

**Item Tax Templates and taxes**
- Charge sales tax through Item Tax Templates and the invoice's taxes, on the accounts set on the Company.
- For goods that aren't at the standard rate, set the template's *Sales Tax Type*: reduced rate, zero-rated,
  exempt, processing or conversion, FED in sales tax mode, SRO 297(I)/2023 or electric vehicles. Set the *SRO
  Schedule No* and *SRO Serial No* where FBR requires them. Invoice lines take these from their tax template.
- Lines without a sales tax type are reported at the standard rate, or as third schedule goods when tax is charged
  on the retail price.

**Modes of payment** (FBR POS)
- FBR POS reports how the invoice was paid from the *Type* of its Mode of Payment: Cash, Card or Cheque. Any other
  type, several payments or a mix with loyalty points is reported as mixed.

**POS IDs** (FBR POS)
- Each invoice is posted under the *Default FBR POS ID* from FBR POS Settings, unless its own *FBR POSID* is set.

## Installation

FBR Integration needs ParaLogic's forks of Frappe and ERPNext. Create a bench and install ERPNext as described in
[ParaLogic's ERPNext README](https://github.com/ParaLogicTech/erpnext), then:

```bash
bench get-app https://github.com/ParaLogicTech/fbr_integration --branch version-15
bench --site <site> install-app fbr_integration
```

Python 3.11+. `version-15` is the only maintained branch.

## Reporting issues

- **Bugs**: open an issue on [ParaLogicTech/fbr_integration](https://github.com/ParaLogicTech/fbr_integration/issues).
- **Security issues**: don't open a public issue. Report them privately through
  [GitHub's private vulnerability reporting](https://github.com/ParaLogicTech/fbr_integration/security/advisories/new).
  See [SECURITY.md](SECURITY.md).

## Contributing

1. Branch from `version-15` and open a pull request against `version-15` on this repository.
2. Run `pre-commit install` once per checkout, and add tests for what you change. The tests simulate FBR's replies and
   never contact FBR. When checking by hand, use the FBR Digital Invoicing sandbox, never FBR's live services.
3. Commit messages follow [Conventional Commits](https://www.conventionalcommits.org) (`fix: …`, `feat: …`), and so do
   pull request titles: they decide the next version.
4. Fill in the "Release notes" section of the pull request template for changes users will notice, in plain words for
   System Managers.

## Releases

Versions are `15.MINOR.PATCH`, numbered by this repository. On each day with new merges into `version-15`, the
Prepare Release workflow opens a release pull request:
- a minor release when a merged pull request's title starts with `feat`, a patch release otherwise;
- the merged pull requests' release notes, collected into `fbr_integration/change_log/v15/v15_MINOR_PATCH.md`. Edit them
  in the release pull request if needed, keeping each item on one line (GitHub's release page shows every line break).
  System Managers see them after their site is updated.

Merging it publishes the [GitHub release](https://github.com/ParaLogicTech/fbr_integration/releases).

## License

GNU General Public License v3, see [license.txt](license.txt).
