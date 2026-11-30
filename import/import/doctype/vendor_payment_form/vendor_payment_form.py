# Copyright (c) 2026, Pragati Dike and contributors
# For license information, please see license.txt

import hmac
from urllib.parse import quote

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, get_url

DOCTYPE = "Vendor Payment Form"
PAGE_ROUTE = "/vendor-payment-forms"

# (fieldname, label) shown in the email
DETAIL_FIELDS = [
	("supplier", "Supplier"),
	("vendor_type", "Vendor Type"),
	("service_type", "Service Type"),
	("invoice_no", "Invoice No."),
	("invoice_value", "Invoice Value"),
	("boe_no", "BOE No"),
	("mawb_no", "MAWB No"),
	("hawb_no", "HAWB No"),
]

# fields the supplier may change from the web page
SUPPLIER_EDITABLE_FIELDS = ["service_type", "invoice_no", "invoice_value", "boe_no", "mawb_no", "hawb_no"]

EMAIL_TEMPLATE = """
<p>Dear {{ supplier | e }},</p>
<p>Please use the link below to fill in or update the details for
<b>Vendor Payment Form {{ name | e }}</b>.</p>
{% if remark %}
<p style="color:#D93025;"><b>Correction requested:</b> {{ remark | e }}</p>
{% endif %}
{% if rows %}
<p>Details filled so far:</p>
<table style="border-collapse:collapse; font-size:14px;">
{% for row in rows %}
<tr>
	<td style="border:1px solid #DADCE0; padding:6px 12px; background:#F8F9FA;">{{ row[0] | e }}</td>
	<td style="border:1px solid #DADCE0; padding:6px 12px;">{{ row[1] | e }}</td>
</tr>
{% endfor %}
</table>
{% endif %}
<p style="margin:24px 0;">
	<a href="{{ link }}" style="background:#673AB7; color:#ffffff; padding:10px 22px; border-radius:4px; text-decoration:none;">Open Vendor Payment Form</a>
</p>
<p style="font-size:12px; color:#5F6368;">If the button does not work, copy this link into your browser:<br>{{ link }}</p>
"""


class VendorPaymentForm(Document):
	def before_save(self):
		# one unguessable key per document; it is part of the link emailed to the supplier
		if not self.access_key:
			self.access_key = frappe.generate_hash(length=32)

	def on_update(self):
		if self.docstatus != 0 or self.flags.from_supplier_portal or self.flags.skip_form_email:
			return

		# a new correction remark re-opens the form for the supplier
		if self.remark and self.supplier_submitted and self.has_value_changed("remark"):
			self.supplier_submitted = 0
			self.db_set("supplier_submitted", 0, update_modified=False)

		# email on every draft save that actually changed the form (skips pure workflow transitions)
		watched = [fieldname for fieldname, label in DETAIL_FIELDS] + ["remark"]
		if self.flags.in_insert or any(self.has_value_changed(fieldname) for fieldname in watched):
			self.send_form_email()

	# ------------------------------------------------------------------ helpers
	def ensure_access_key(self):
		if not self.access_key:
			self.access_key = frappe.generate_hash(length=32)
			self.db_set("access_key", self.access_key, update_modified=False)

	def get_supplier_email(self):
		"""email_id -> Supplier email -> primary Contact -> primary Address (same order as Payment Requisition)."""
		if self.email_id:
			return self.email_id
		if not self.supplier:
			return None

		supplier = frappe.db.get_value(
			"Supplier",
			self.supplier,
			["email_id", "supplier_primary_contact", "supplier_primary_address"],
			as_dict=True,
		)
		if not supplier:
			return None
		if supplier.email_id:
			return supplier.email_id
		if supplier.supplier_primary_contact:
			email = frappe.db.get_value("Contact", supplier.supplier_primary_contact, "email_id")
			if email:
				return email
		if supplier.supplier_primary_address:
			email = frappe.db.get_value("Address", supplier.supplier_primary_address, "email_id")
			if email:
				return email
		return None

	def get_form_link(self):
		return get_url(f"{PAGE_ROUTE}?name={quote(self.name)}&key={self.access_key}")

	def send_form_email(self, raise_error=False):
		"""Email the supplier the form link + details filled so far. Returns the recipient."""
		recipient = self.get_supplier_email()
		if not recipient:
			msg = _("Supplier email id not found. The Vendor Payment Form email was not sent.")
			if raise_error:
				frappe.throw(msg)
			frappe.msgprint(msg, indicator="orange", alert=True)
			return None

		try:
			self.ensure_access_key()
			rows = [[label, cstr(self.get(fieldname))] for fieldname, label in DETAIL_FIELDS if self.get(fieldname)]
			message = frappe.render_template(
				EMAIL_TEMPLATE,
				{
					"supplier": self.supplier,
					"name": self.name,
					"remark": self.remark,
					"rows": rows,
					"link": self.get_form_link(),
				},
			)
			frappe.sendmail(
				recipients=[recipient],
				subject=f"Vendor Payment Form {self.name}",
				message=message,
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
		except Exception:
			frappe.log_error(title="Vendor Payment Form email failed")
			if raise_error:
				raise
			frappe.msgprint(
				_("The document was saved but the email could not be sent. Check the Error Log."),
				indicator="red",
				alert=True,
			)
			return None

		frappe.msgprint(_("Email sent to {0}").format(recipient), indicator="green", alert=True)
		return recipient


# ---------------------------------------------------------------------- Send Form button
@frappe.whitelist()
def send_vendor_payment_form(name):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")

	if doc.docstatus != 0:
		frappe.throw(_("The form can only be sent while the document is in Draft."))

	doc.ensure_access_key()

	# sending the form re-opens it, so the supplier can fill / correct it again
	if doc.supplier_submitted:
		doc.db_set("supplier_submitted", 0, update_modified=False)

	recipient = doc.send_form_email(raise_error=True)
	doc.add_comment("Info", _("Form link sent to {0}").format(recipient))
	return {"sent_to": recipient}


# ---------------------------------------------------------------------- guest (supplier) APIs
def _get_doc_for_link(name, key):
	invalid = _("Invalid or expired link.")
	if not name or not key or not frappe.db.exists(DOCTYPE, name):
		frappe.throw(invalid, frappe.PermissionError)

	doc = frappe.get_doc(DOCTYPE, name)
	if not doc.access_key or not hmac.compare_digest(cstr(doc.access_key), cstr(key)):
		frappe.throw(invalid, frappe.PermissionError)
	return doc


@frappe.whitelist(allow_guest=True)
def get_vendor_payment_form_data(name=None, key=None):
	doc = _get_doc_for_link(name, key)

	return {
		"name": doc.name,
		"supplier": doc.supplier,
		"vendor_type": doc.vendor_type,
		"service_type": doc.service_type,
		"invoice_no": doc.invoice_no,
		"invoice_value": doc.invoice_value,
		"boe_no": doc.boe_no,
		"mawb_no": doc.mawb_no,
		"hawb_no": doc.hawb_no,
		"remark": doc.remark,
		"attachments": [row.attachment for row in doc.attachment if row.attachment],
		# True once the supplier has submitted (and nobody re-opened it) or the doc is no longer a draft
		"closed": bool(doc.docstatus != 0 or doc.supplier_submitted),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def save_vendor_payment_form(payload=None):
	"""payload with name + key updates that Vendor Payment Form; without name it creates a new one."""
	payload = frappe.parse_json(payload) if isinstance(payload, str) else (payload or {})

	name = payload.get("name")
	if name:
		doc = _get_doc_for_link(name, payload.get("key"))
		if doc.docstatus != 0:
			frappe.throw(_("This form has already been processed and can no longer be edited."))
		# supplier never changes; vendor type only if the document does not have one yet
		if not doc.vendor_type and payload.get("vendor_type"):
			doc.vendor_type = payload.get("vendor_type")
	else:
		supplier = payload.get("supplier")
		if not supplier or not frappe.db.exists("Supplier", supplier):
			frappe.throw(_("Please select a valid supplier."))
		doc = frappe.new_doc(DOCTYPE)
		doc.supplier = supplier
		doc.vendor_type = payload.get("vendor_type")

	for fieldname in SUPPLIER_EDITABLE_FIELDS:
		if fieldname in payload:
			doc.set(fieldname, cstr(payload.get(fieldname)).strip())

	if not doc.invoice_no:
		frappe.throw(_("Invoice no. is required."))

	doc.supplier_submitted = 1

	# guest user: bypass permission checks and keep the draft-save email quiet
	doc.flags.ignore_permissions = True
	doc.flags.from_supplier_portal = True

	if name:
		doc.save()
	else:
		doc.insert()

	# key is returned so a form created from the page can receive attachments in the same visit
	return {"name": doc.name, "key": doc.access_key}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def upload_vendor_payment_attachment(name=None, key=None):
	"""Guest upload of one file to a Vendor Payment Form. Access is checked with the form's key, so the
	site-wide "Allow Guests to Upload Files" setting is not needed. Adds a row to the Attachment table."""
	doc = _get_doc_for_link(name, key)
	if doc.docstatus != 0:
		frappe.throw(_("This form has already been processed and can no longer be edited."))

	uploaded = frappe.request.files.get("file")
	if not uploaded or not uploaded.filename:
		frappe.throw(_("No file received."))

	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": uploaded.filename,
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": doc.name,
			"is_private": 1,
			"content": uploaded.stream.read(),
		}
	)
	file_doc.flags.ignore_permissions = True
	file_doc.insert()

	doc.append("attachment", {"attachment": file_doc.file_url})
	doc.flags.ignore_permissions = True
	doc.flags.from_supplier_portal = True
	doc.save()

	return {"file_url": file_doc.file_url}