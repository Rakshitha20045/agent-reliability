# Dataset and data architecture

The local application uses UCI Online Retail II, a UK online retailer's transaction lines over two years. The pinned workbook has two sheets, **Year 2009-2010** and **Year 2010-2011**, with 525,461 and 541,910 rows respectively, totaling 1,067,371. Fields are invoice, stock code, description, quantity, invoice date, unit price, customer ID and country. The [profile](../data/profile.json) records duplicates, cancellations and missing customer IDs.

Daqing Chen, *Online Retail II*, UCI Machine Learning Repository, 2012. DOI `10.24432/C5CG6D`. CC BY 4.0. The ingestion derives row IDs and normalizes time and decimal price representations. [Dataset and citation](https://archive.ics.uci.edu/dataset/502/online%2Bretail%2Bii) · [License](https://creativecommons.org/licenses/by/4.0/)

## Ingestion, storage and access

1. The [ingestion command](../src/agent_reliability/ingest.py) downloads the canonical archive and verifies its SHA-256. OpenPyXL streams both sheets. The import and stored checksum/profile are committed together. Repeated ingestion recognizes the stored checksum.
2. Stable row IDs encode the worksheet and physical Excel row. Ingestion preserves duplicates, cancellations and null values. Row identity does not depend on invoice or customer-ID continuity.
3. PostgreSQL stores source rows in retail.lines and the version/profile in retail.snapshot. The restricted reader can select retail.visible_lines, which omits customer IDs, and the snapshot hash. FastAPI and direct SQL use the same store; queries are bounded and parameterized. [Schema](../infra/init.sql) · [FastAPI](../src/agent_reliability/api.py) · [SQL store](../src/agent_reliability/retail.py)
4. A scope uses an inclusive start, exclusive end and optional exact country and stock-code filters. Supported operations are count, list, gross purchase sales and quantity grouped by country. Counts and lists retain all scoped rows. Purchase metrics require positive quantity, nonnegative price and a present noncancellation invoice. Grouped quantity omits missing countries. [Contracts](../src/agent_reliability/contracts.py) · [Business rules](../src/agent_reliability/retail.py)

## Original workbook verification

![Independent workbook and shared PostgreSQL evidence paths](assets/architecture/independent-source-verification.svg)

REST and SQL can agree on the same incomplete PostgreSQL snapshot. The [reference builder](../src/agent_reliability/source_reference.py) reads the pinned original workbook directly, independently of ingestion and queries. It emits schema/version identifiers, archive and workbook hashes, country counts and fingerprint aggregates for the whole workbook, each worksheet, each month and each populated month-country scope. Stable identities support identity comparison; canonical row encoding supports content comparison. Counts expose changes in volume but cannot by themselves expose an equal-count replacement.

The runtime checks the declared dataset version and a supported scope before using the reference. The implemented scope is one full calendar month within the manifest range, optionally with an exact country filter. Stock-code filters and other date ranges are outside the reference contract. Counts and fingerprints are reconciled against retrieved rows and available path evidence. Shared mismatches, incompatible versions or insufficient evidence can lead to a withheld answer. A declared version alone does not establish intact data.

The manifest verifies agreement with the pinned workbook snapshot. It cannot establish the workbook's factual accuracy or restore missing database records. Normal operation assumes a stable snapshot across reads. [CLI setup](getting-started.md#enable-workbook-verification) · [Measured results](results.md#adaptive-verification-and-source-integrity)
