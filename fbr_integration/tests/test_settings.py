from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from fbr_integration.fbr_integration.doctype.fbr_digital_invoicing_settings import fbr_digital_invoicing_settings
from fbr_integration.fbr_integration.doctype.fbr_pos_settings import fbr_pos_settings
from fbr_integration.fbr_integration.utils import override_sales_invoice_dashboard


class TestSettings(FrappeTestCase):
	def test_site_config_must_allow_it(self):
		for doctype, enable_field, module, setup in (
			("FBR Digital Invoicing Settings", "enable_fbr_di", fbr_digital_invoicing_settings, "setup_fbr_di_fields"),
			("FBR POS Settings", "enable_fbr_pos", fbr_pos_settings, "setup_fbr_pos_fields"),
		):
			settings = frappe.new_doc(doctype)
			settings.set(enable_field, 1)

			with patch.object(module, setup) as setup_fields:
				with patch.dict(frappe.local.conf, {enable_field: 0}):
					self.assertRaises(frappe.ValidationError, settings.validate)
				setup_fields.assert_not_called()

				with patch.dict(frappe.local.conf, {enable_field: 1}):
					settings.validate()
				setup_fields.assert_called_once()

	def test_request_logs_in_dashboard(self):
		def get_reference_items():
			data = override_sales_invoice_dashboard({"transactions": [{"label": "Reference", "items": ["Timesheet"]}]})
			return data["transactions"][0]["items"]

		self.addCleanup(frappe.clear_cache)
		frappe.db.set_single_value("FBR POS Settings", "enable_fbr_pos", 0)
		frappe.db.set_single_value("FBR Digital Invoicing Settings", "enable_fbr_di", 0)
		self.assertEqual(get_reference_items(), ["Timesheet"])

		frappe.db.set_single_value("FBR Digital Invoicing Settings", "enable_fbr_di", 1)
		self.assertEqual(get_reference_items(), ["Timesheet", "Integration Request"])
