# MySQL schema contract

The two SQL files in this directory are the database source of truth for
application reads and writes:

- `material_schema_mysql_draft.sql` creates `infrared_materials`.
- `device_schema_mysql_draft.sql` creates `infrared_devices`.

`Record_ID` is a database-managed technical primary key on every child table.
It is deliberately absent from the extraction JSON Schema: an extractor must
not invent it, and MySQL assigns it at insert time. The scientific foreign key
(`Sample_ID` or `Device_ID`) remains part of every child record.

The DDL is a bootstrap script for a new database. `CREATE TABLE IF NOT EXISTS`
does not migrate a database that was created from an older draft. Any deployed
instance must use a separately reviewed migration before this DDL is applied.

## Controlled vocabulary and missing-value policy

The 35-table JSON Schemas and MySQL DDL keep each field's approved canonical
vocabulary as guidance and normalize configured aliases. They also accept a
source-backed explicit term outside that list verbatim in the same string field,
with evidence and a vocabulary-extension review flag. The generic fallback
placeholders `other`, `unspecified`, `unknown`, `unk`, `N/A`, and related
missing-value phrases are rejected. A local field-level review may write
uppercase `NA` only after confirming `not_reported`, `not_applicable`, or a
reviewed ambiguous value and recording the reason and evidence. Incomplete,
unreadable, and pending sources stay NULL. Existing historical rows are not
rewritten by this contract update.

The two databases intentionally do not use a physical cross-database foreign
key from `infrared_devices.Device_Master.Sample_ID` to the materials database.
The application validator must resolve that logical link before a device write.

## Entity ID policy

The extraction plan uses short, paper-local temporary IDs such as `S01` and `D01`.
They are only valid inside one run and are retained in the candidate/staging
audit trail. Before projecting a candidate into the 35 scientific tables, the
exporter deterministically resolves them to globally unique IDs:

```text
S01 + paper_id  -> S-<paper_id>-01
D01 + paper_id  -> D-<paper_id>-01
```

For example, `S01` in paper `paper-001` becomes
`S-paper-001-01`. The paper's original identifier remains in
`Sample_Alias`/`Device_Alias`. `Device_Master.Sample_ID` is populated only
from an explicit device-to-sample link in the extraction plan once it is resolved to the
global sample ID. The resolver writes `entity_id_map.json` beside the run and
keeps a type mismatch unresolved instead of inventing a cross-type ID.
