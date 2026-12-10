# M02 Journey: data and components

- `fixtures/forge-journey.csv` was authored for this project to have independently calculable outcomes. All visitors, source labels and events are fictional. No live data, external analytics account, or sample obtained through a paid query was used.
- An operator can import a local, authorized CSV in the documented event-level schema. Consent, purpose limitation and downstream sharing are the operator's responsibility. Aggregated Google Analytics standard report exports are not interchangeable with event-level path records.
- [Python sqlite3](https://docs.python.org/3/library/sqlite3.html) and [SQLite window functions](https://www.sqlite.org/windowfunctions.html) are the existing implementation foundation; the additional journey verifier uses their built-in parameter binding and `ROW_NUMBER`, no vendor code is copied. See [SQLite licensing](https://www.sqlite.org/copyright.html). No new library installation.
- The optional [Google Analytics Data API](https://developers.google.com/analytics/devguides/reporting/data/v1/rest) and [obfuscated ecommerce BigQuery sample](https://developers.google.com/analytics/bigquery/web-ecommerce-demo-dataset) were identified. No GA4 adapter, credentialed request or GA4 fixture is included; no live/provider verification claim. Use a genuinely authorized event-level extract or independently review data rights and query cost before integrating it.
- Project license selection and any public distribution remain under owner approval.

## Historical purchase-only evidence (UCI Online Retail)

Chen, D. (2015). *Online Retail* [Dataset]. UCI Machine Learning Repository.
[DOI 10.24432/C5BW33](https://doi.org/10.24432/C5BW33) · [Publisher
dataset/field documentation](https://archive.ics.uci.edu/dataset/352/online+retail)
· [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

M02 derives month-level repeat-purchase counts only. The application contains
no original rows, source identifiers, transaction/purchaser-level exports,
rough representations of browsing events, sign-in, or live integrations.
No claim that public numeric customer IDs are necessarily legally anonymous;
they are treated as pseudonymous and used only in an in-memory transformation.
See [purchase study and reproduction evidence](PURCHASE-COHORTS.md).
