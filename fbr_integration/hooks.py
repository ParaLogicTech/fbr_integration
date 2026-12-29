app_name = "fbr_integration"
app_title = "FBR Integration"
app_publisher = "ParaLogic"
app_description = "FBR Integration"
app_email = "info@paralogic.io"
app_license = "gpl-3.0"

required_apps = ["ParaLogicTech/erpnext"]

# Whitelisted methods are for desk users; mark any a website user needs with @frappe.whitelist(allow_website=True)
desk_only_whitelist = True

doc_events = {
	"Sales Invoice": {
		"onload": "fbr_integration.fbr_integration.fbr_status.set_fbr_status_onload",
		"validate": [
			"fbr_integration.fbr_integration.fbr_di_integration.validate_fbr_di_invoice",
			"fbr_integration.fbr_integration.fbr_pos_integration.validate_fbr_pos_invoice",
		],
		"on_submit": [
			"fbr_integration.fbr_integration.fbr_di_integration.on_submit_fbr_di_invoice",
			"fbr_integration.fbr_integration.fbr_pos_integration.on_submit_fbr_pos_invoice",
		],
		"before_cancel": [
			"fbr_integration.fbr_integration.fbr_di_integration.before_cancel_fbr_di_invoice",
			"fbr_integration.fbr_integration.fbr_pos_integration.before_cancel_fbr_pos_invoice",
		],
		"validate_fbr_di_invoice": [
			"fbr_integration.fbr_integration.fbr_di_integration.validate_fbr_di_invoice",
		],
		"validate_fbr_di_invoice_data": [
			"fbr_integration.fbr_integration.fbr_di_integration.validate_fbr_di_invoice_data",
		],
	},
}

doctype_js = {
	"Sales Invoice": "overrides/sales_invoice_hooks.js",
}

override_doctype_dashboards = {
	"Sales Invoice": "fbr_integration.fbr_integration.utils.override_sales_invoice_dashboard",
}

scheduler_events = {
	"hourly_long": [
		"fbr_integration.fbr_integration.fbr_di_integration.post_fbr_di_invoices_without_number",
		"fbr_integration.fbr_integration.fbr_pos_integration.post_fbr_pos_invoices_without_number",
	],
}

transaction_controller_init = [
	"fbr_integration.overrides.item_details_hooks.transaction_controller_init_hook",
]

get_item_tax_template_details = [
	"fbr_integration.overrides.item_details_hooks.get_item_tax_template_details_hook",
]

additional_sales_invoice_no_fields = [
	"fbr_di_invoice_no", "fbr_pos_invoice_no",
]

fixtures = [
	{
		"doctype": "Custom Field",
		"filters": {
			"name": ["in", [
				"Sales Invoice-fbr_pos_details_tab",
				"Sales Invoice-fbr_di_details_tab",

				"UOM-fbr_uom",

				"Customs Tariff Number-sec_fbr",
				"Customs Tariff Number-fbr_qty_uom",
				"Customs Tariff Number-fbr_cb_1",
				"Customs Tariff Number-fbr_convert_uom",

				"Item Tax Template-sec_fbr",
				"Item Tax Template-fbr_sales_tax_type",
				"Item Tax Template-cb_fbr_1",
				"Item Tax Template-fbr_sro_schedule_no",
				"Item Tax Template-cb_fbr_2",
				"Item Tax Template-fbr_sro_serial_no",
			]],
		},
	},
]
