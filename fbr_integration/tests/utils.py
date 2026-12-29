import json
from typing import ClassVar
from unittest.mock import patch

import frappe
import responses
from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice
from erpnext.stock.doctype.item.test_item import make_item
from frappe.tests.utils import FrappeTestCase
from responses.registries import OrderedRegistry

from fbr_integration.fbr_integration.utils import insert_request_log

COMPANY = "_Test Company"
REGISTERED = "_Test Customer"
UNREGISTERED = "_Test Customer 1"

SALES_TAX = "_Test Account VAT - _TC"
FURTHER_TAX = "_Test Account CST - _TC"
EXTRA_TAX = "_Test Account Excise Duty - _TC"

HS_CODE = "0101.2100"
OTHER_HS_CODE = "0202.3000"
ITEM = "_Test FBR Item"
SAME_CODE_ITEM = "_Test FBR Item 2"
OTHER_CODE_ITEM = "_Test FBR Item 3"
NO_CODE_ITEM = "_Test FBR Item Without HS Code"

# For `test_dependencies` in the test modules
TEST_RECORDS = [
	"Company", "Account", "Cost Center", "Warehouse", "Customer", "Item", "Fiscal Year", "Mode of Payment",
	"User",
]


class FBRTestCase(FrappeTestCase):
	"""Requests to FBR get a simulated reply, or a connection error if the test gives none: nothing is sent.
	Each test's changes are rolled back."""

	settings_doctype = None
	enable_field = None
	settings: ClassVar[dict] = {}

	@classmethod
	def setUpClass(cls):
		cls.enterClassContext(patch.dict(frappe.local.conf, {cls.enable_field: 1}))
		cls.addClassCleanup(frappe.clear_cache)
		super().setUpClass()

		# Adds the fields to Sales Invoice, which commits
		settings = frappe.get_single(cls.settings_doctype)
		settings.update({cls.enable_field: 1, **cls.settings})
		settings.save()

		make_fbr_items()

	def setUp(self):
		frappe.db.savepoint("before_fbr_test")
		self.addCleanup(frappe.clear_cache)
		self.addCleanup(frappe.db.rollback, save_point="before_fbr_test")
		self.addCleanup(frappe.set_user, "Administrator")

		frappe.clear_messages()
		frappe.flags.fbr_pos_connection_error = None

		# The code under test commits and rolls back
		self.commit = self.enterContext(patch.object(frappe.local.db, "commit"))
		self.enqueued = []
		self.enqueue = frappe.enqueue
		self.enterContext(patch.object(frappe, "enqueue", self.fake_enqueue))

		self.replies = responses.RequestsMock(assert_all_requests_are_fired=False, registry=OrderedRegistry)
		self.replies.start()
		self.addCleanup(self.replies.stop, allow_assert=False)
		self.addCleanup(self.check_requests)

		frappe.db.set_value("Company", COMPANY, {
			"tax_id": "7654321-0",
			"sales_tax_account": SALES_TAX,
			"further_tax_account": FURTHER_TAX,
			"extra_tax_account": EXTRA_TAX,
		})
		frappe.db.set_value("Customer", REGISTERED, {"tax_id": "1234567-8", "tax_strn": "1234567890123"})
		frappe.db.set_value("Customer", UNREGISTERED, {"tax_id": None, "tax_cnic": "35202-1234567-1", "tax_strn": None})

	def check_requests(self):
		"""The app handles connection errors, which would hide a request the test didn't expect"""
		for call in self.replies.calls:
			self.assertNotIn("Connection refused by Responses", str(call.response))

	def fake_enqueue(self, method, **kwargs):
		"""Writes request logs at once, and keeps the app's other jobs in `self.enqueued`"""
		if method is insert_request_log:
			for key in ("now", "queue"):
				kwargs.pop(key, None)
			return method(**kwargs)

		if getattr(method, "__module__", "").startswith("fbr_integration."):
			self.enqueued.append((method, kwargs))
			return None

		return self.enqueue(method, **kwargs)

	def reply(self, url, body=None, status=200):
		"""Replies are used once, in order: a dict or list is sent as JSON, an exception is raised"""
		if isinstance(body, dict | list):
			body = json.dumps(body)

		self.replies.add(responses.POST, url, body=body or "", status=status)

	def get_sent(self, index=-1):
		return json.loads(self.replies.calls[index].request.body)

	def change_settings(self, **values):
		frappe.db.set_single_value(self.settings_doctype, values)


def make_tax_invoice(items=None, taxes=None, customer=REGISTERED, submit=False, **values):
	"""items: (item_code, qty, rate[, other row fields]); taxes: (account, rate)"""
	invoice = create_sales_invoice(customer=customer, do_not_save=1)
	invoice.has_stin = 1
	invoice.items = []

	for item_code, qty, rate, *row_values in items or [(ITEM, 2, 100)]:
		invoice.append("items", {
			"item_code": item_code,
			"qty": qty,
			"rate": rate,
			"income_account": "Sales - _TC",
			"cost_center": "_Test Cost Center - _TC",
			**(row_values[0] if row_values else {}),
		})

	for account, rate in taxes if taxes is not None else [(SALES_TAX, 18)]:
		invoice.append("taxes", {
			"account_head": account,
			"rate": rate,
			"charge_type": "On Net Total",
			"description": account,
			"cost_center": "_Test Cost Center - _TC",
		})

	invoice.update(values)
	invoice.insert()
	if submit:
		invoice.submit()

	return invoice


def make_fbr_items():
	for tariff_number, description in ((HS_CODE, "Horses"), (OTHER_HS_CODE, "Boneless beef")):
		if not frappe.db.exists("Customs Tariff Number", tariff_number):
			frappe.get_doc({
				"doctype": "Customs Tariff Number",
				"tariff_number": tariff_number,
				"description": description,
			}).insert()

	for item_code, hs_code in (
		(ITEM, HS_CODE),
		(SAME_CODE_ITEM, HS_CODE),
		(OTHER_CODE_ITEM, OTHER_HS_CODE),
		(NO_CODE_ITEM, None),
	):
		make_item(item_code, {"is_stock_item": 0, "customs_tariff_number": hs_code})


def make_item_tax_template(title, tax_rates, **values):
	if not frappe.db.exists("Item Tax Template", title):
		frappe.get_doc({
			"doctype": "Item Tax Template",
			"title": title,
			"taxes": [{"tax_type": account, "tax_rate": rate} for account, rate in tax_rates.items()],
			**values,
		}).insert()

	return title


def make_address(title, province, link_doctype, link_name):
	address = frappe.get_doc({
		"doctype": "Address",
		"address_title": title,
		"address_type": "Billing",
		"address_line1": "1 Test Road",
		"city": "Test City",
		"state": province,
		"country": "Pakistan",
		"links": [{"link_doctype": link_doctype, "link_name": link_name}],
	}).insert()
	return address.name


def get_last_request_name(invoice):
	"""What the form sends once someone confirms they checked with FBR"""
	logs = get_request_logs(invoice)
	return logs[-1].name if logs else None


def get_request_logs(invoice):
	return frappe.get_all("Integration Request", {
		"reference_doctype": "Sales Invoice",
		"reference_docname": invoice.name,
	}, ["name", "status", "request_id", "request_description", "output", "error"], order_by="creation, name")
