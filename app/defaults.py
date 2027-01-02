"""Fields used when a model is created without any. Chosen for invoices and receipts."""

DEFAULT_FIELDS = [
    {"name": "vendor_name", "type": "text", "description": "Business that issued the document"},
    {"name": "document_number", "type": "text", "description": "Invoice or receipt number"},
    {"name": "document_date", "type": "date", "description": "Date the document was issued"},
    {"name": "due_date", "type": "date", "description": "Date payment is due"},
    {"name": "currency", "type": "text", "description": "Three-letter currency code, e.g. SGD"},
    {"name": "subtotal", "type": "number", "description": "Amount before tax"},
    {"name": "tax_amount", "type": "number", "description": "Total tax, such as GST or VAT"},
    {"name": "total_amount", "type": "number", "description": "Final amount including tax"},
]
