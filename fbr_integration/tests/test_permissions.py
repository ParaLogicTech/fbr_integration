import frappe
from frappe.tests.utils import FrappeTestCase

from fbr_integration.fbr_integration.fbr_di_integration import refresh_fbr_di_values, sync_fbr_di_invoice
from fbr_integration.fbr_integration.fbr_pos_integration import sync_fbr_pos_invoice

METHODS = [refresh_fbr_di_values, sync_fbr_di_invoice, sync_fbr_pos_invoice]


class TestPermissions(FrappeTestCase):
	def test_methods_are_for_desk_users(self):
		for method in METHODS:
			frappe.is_whitelisted(method)

		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(get_website_user())
		for method in METHODS:
			self.assertRaises(frappe.PermissionError, frappe.is_whitelisted, method)


def get_website_user():
	user = frappe.get_doc({
		"doctype": "User",
		"email": "_test_fbr_website_user@example.com",
		"first_name": "_Test FBR Website User",
		"user_type": "Website User",
		"send_welcome_email": 0,
	}).insert(ignore_if_duplicate=True)
	return user.name
