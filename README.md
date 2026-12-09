# Bellhaven CRM Sync

Clipboard take-home for a Sales Operations Analyst. The job is to compare senior living communities listed on the public Bellhaven website with accounts stored in a practice CRM, then show where they disagree.

Nothing in this project changes the CRM. Creating or editing a record requires an explicit human approval later. That rule is also enforced in `bellhaven_sync/safety.py`.

## What is installed

Checked on this machine:

- Python 3.13.17
- Git 2.50.1

SQLite comes with Python (`sqlite3`). It is not a separate install. The other libraries are listed in `requirements.txt`:

- Requests talks to the CRM API
- Beautiful Soup reads the public website HTML
- RapidFuzz compares names that are similar but not identical
- Streamlit is the local review screen
- Pytest runs the safety checks

## Setup

From this folder:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Put your candidate token in `.env` as `BELLHAVEN_API_TOKEN`. Leave the write switch as `no`.

```bash
pytest
streamlit run app.py
```

The status page only shows whether setup looks ready. It does not download or edit CRM data.

## What stays out of Git

`.gitignore` excludes:

- `.env` and other credential files
- the virtual environment
- SQLite databases (`*.db`, `*.sqlite`, `*.sqlite3`)
- `data/`, `private/`, `exports/`, and `crm_cache/`

Do not commit tokens, database files, or downloaded CRM records.

## What was verified

Inspection date: 8 December 2026. Facts below were read from the live site or the OpenAPI file. They were not guessed.

### Public website

Base: `https://analyst-assessment-production.up.railway.app/`

| Page | What it contains |
| --- | --- |
| `/` | Home. Says Bellhaven serves **35** communities. Links to Bellhaven Meadows of Findlay. |
| `/communities` | Directory. Says **34** communities, split across 3 pages, 16 cards per page (the last page has 2). |
| `/communities?page=2` and `?page=3` | The rest of those 34 cards. `?page=4` repeats page 3 instead of returning an error. |
| `/about` | Founded in 2003. Operates in Ohio, Michigan, Indiana, and Pennsylvania. Mentions Harborview Care Group (2025) and Cedar Trail (2026). |
| `/communities/{slug}` | One community. Sampled four pages (Findlay, Maplewood, Erie, and Amberly Manor). Each showed the same four labels: Address, Care Offerings, Administrator, Phone. |

Directory cards show the community name, a "City, ST" line, one or more care badges, and a link. They do not show the street address, phone, or administrator. Those appear on the detail page.

Bellhaven Meadows of Findlay has a working detail page and is mentioned on the home page, but its link was not among the 34 directory cards. The home page count (35) and the directory count (34) differ by that one community. That is an early mismatch to reconcile later, not a finished conclusion about the CRM.

Other naming clues on the public site: "Amberly Manor" and "The Arbors at Bellhaven - Dayton" do not follow the usual "Bellhaven of …" pattern. The About page's mention of acquired groups is useful context when names do not match.

### CRM API

Documentation page: `https://analyst-assessment-production.up.railway.app/api/docs`

That page is Swagger UI titled "Bellhaven CRM Sandbox API" version 0.1.0. It loads the schema from `/api/openapi.json` (confirmed in the page source). There is no schema at `/openapi.json`.

Verified routes:

| Method | Path | Role |
| --- | --- | --- |
| GET | `/api/v1/me` | Read. Who the token belongs to. |
| GET | `/api/v1/accounts` | Read. List accounts. |
| GET | `/api/v1/accounts/{account_id}` | Read. One account. |
| POST | `/api/v1/accounts` | Write. Create an account. Do not call. |
| PATCH | `/api/v1/accounts/{account_id}` | Write. Update an account. Do not call. |
| GET | `/api/v1/contacts` | Read. List contacts. |
| GET | `/api/v1/contacts/{contact_id}` | Read. One contact. |
| POST | `/api/v1/contacts` | Write. Create a contact. Do not call. |
| PATCH | `/api/v1/contacts/{contact_id}` | Write. Update a contact. Do not call. |

No DELETE route is published.

Account list filters published in the schema: `q`, `city`, `state`, `zip`, `street`, `parent_id`, `page` (default 1), `page_size` (default 50).

Contact list filters: `account_id`, `q`, `page` (default 1), `page_size` (default 50).

A read without a token returns HTTP 401 and this message:

```text
Provide your candidate token as: Authorization: Bearer <token>
```

The OpenAPI file does not list a security scheme, and it does not list account or contact fields. Response schemas are empty. Create and update operations also have no published request body. Field names still have to be learned from a real authorized read. They are not assumed here.

## Current read-only workflow

`bellhaven_sync/crm_client.py` calls only GET. It checks `GET /api/v1/me`, then pages through `GET /api/v1/accounts` until the number of unique account ids equals the `total` in the response. POST and PATCH are refused in code.

`bellhaven_sync/website.py` reads the public directory and also follows community links on the home and about pages, so a facility such as Findlay is included even when the directory omits it. Each detail page supplies the name, street, city, state, ZIP, care offerings, and source URL.

`bellhaven_sync/checks.py` looks for blank fields, duplicate website names, and duplicate addresses. Downloaded CRM JSON stays in `private/`, which Git ignores.

`bellhaven_sync/match.py` compares the saved facilities with the saved accounts. A similar name is used only after the street, city, and state agree, or when a PO Box sits in the same city as a strong name. Run the review screen with:

```bash
streamlit run app.py
```

In the review screen, **Approve for CRM write** stores that choice in `private/review_decisions.json`. **Send this approved change** stays disabled while `BELLHAVEN_ALLOW_WRITES=no`. Ambiguous matches and unresolved needs-review rows cannot be sent. A stale Bellhaven account can be approved only to record an explanatory note. That note does not change parent, status, billing, lifetime revenue, or outstanding AR, and it does not guess a new owner.

To send a row you have already approved:

1. Leave the write switch at `no` while you review.
2. Click **Approve for CRM write** only on rows you accept.
3. Set `BELLHAVEN_ALLOW_WRITES=yes` in `.env` and restart `streamlit run app.py`.
4. Open that same row and click **Send this approved change**.
5. Set the switch back to `no`.

A daily run refreshes the website and the CRM, rebuilds proposals, and keeps a previously decided proposal out of the new-work list when its evidence is unchanged. It sends only rows already marked `approved_for_write`. A second run skips anything already applied. If a CHOW create succeeds and the follow-up link fails, the next run links the saved successor id and does not create another account:

```bash
.venv/bin/python -m bellhaven_sync.daily
```

Example schedule, 6:00 every morning, from this folder:

```bash
0 6 * * * cd /path/to/bellhaven-crm-sync && .venv/bin/python -m bellhaven_sync.daily
```

## Safety

- Do not call POST or PATCH.
- `BELLHAVEN_ALLOW_WRITES=yes` is not enough. `assert_write_allowed` also requires a person to pass approval for that specific action.
- Keep downloaded CRM JSON, SQLite files, and exports in the ignored folders above.
