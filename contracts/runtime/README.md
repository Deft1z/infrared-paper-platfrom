# Runtime extraction contracts

These schemas govern intermediate LLM workflow artifacts. They do not replace or
modify the frozen MySQL business contract.

- `extraction_plan.schema.json`: paper scope, explicitly typed temporary entities,
  entity inclusion and source state, relations, downstream mining tasks, and
  unresolved ambiguity.
- `field_value.schema.json`: raw/normalized field value plus evidence, status,
  claim-level source state, and table-row provenance.
- `task_request.schema.json`: provider-neutral request package for one mining task.
- `task_result.schema.json`: table-oriented candidate records returned by a task.
- `candidate_claim.schema.json`: one atomic, evidence-grounded field claim produced deterministically from a task result before table projection.
- `validation_report.schema.json`: machine-readable validation result.

The Claim layer is a runtime/candidate representation. It does not add fields or
tables to the normative MySQL contract.

Candidate extraction is permissive: missing business-required fields remain
reviewable candidates. Only `workflow.publication_gate` checks the formal
database-required fields before a promotion decision. Cross-task parent rows
and linked sample/device entities are reconciled after all extraction tasks;
missing parents stay as candidates with explicit FK review issues and are never
replaced with synthetic master rows.

The extraction plan records inclusion, object type, and source state for each sample or
device entity. Individual claims carry their own source state and optional
`source_row_id`, so one paper may distinguish its experimental result from a
comparison value, a cited result, or a simulation.

Run the final audit with:

```powershell
python scripts/check_publication_gate.py --run-dir <run-directory>
```

The command writes `publication_gate.json` beside the run artifacts. A ready
report is only a promotion decision input; this command does not write to the
formal business database.

Qualified table names (`material.Table` and `device.Table`) are required because
three names occur in both databases. `Quality_Tag_Provenance` is generated from
field evidence after extraction and is intentionally not selected as a mining task.
