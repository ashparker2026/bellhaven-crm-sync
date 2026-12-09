"""Paths checked against the published OpenAPI document.

Source: https://analyst-assessment-production.up.railway.app/api/openapi.json
The Swagger page at /api/docs loads that file. These names were read from the
document. They were not guessed.

The same document does not describe account or contact field names, and it
does not describe a request body for create or update. Do not invent fields.
"""

# Safe to call once a candidate token is available. These are GET routes.
READ_ONLY_PATHS = (
    "/api/v1/me",
    "/api/v1/accounts",
    "/api/v1/accounts/{account_id}",
    "/api/v1/contacts",
    "/api/v1/contacts/{contact_id}",
)

# Present in the API, but this project must not call them without approval.
WRITE_PATHS = (
    ("POST", "/api/v1/accounts"),
    ("PATCH", "/api/v1/accounts/{account_id}"),
    ("POST", "/api/v1/contacts"),
    ("PATCH", "/api/v1/contacts/{contact_id}"),
)

# Query parameter names on GET /api/v1/accounts. Defaults are in the schema:
# page=1 and page_size=50. Other filters default to an empty string.
ACCOUNT_LIST_QUERY_PARAMS = (
    "q",
    "city",
    "state",
    "zip",
    "street",
    "parent_id",
    "page",
    "page_size",
)

# Query parameter names on GET /api/v1/contacts.
CONTACT_LIST_QUERY_PARAMS = (
    "account_id",
    "q",
    "page",
    "page_size",
)

# Labels seen on sampled public community pages. Not CRM field names.
# Confirmed on four detail pages. The other community pages have not been opened yet.
COMMUNITY_DETAIL_LABELS = (
    "Address",
    "Care Offerings",
    "Administrator",
    "Phone",
)
