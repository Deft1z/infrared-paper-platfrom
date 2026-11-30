"""Model-neutral candidate gateway. Evidence presence is NOT semantic entailment."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
from pathlib import Path

from infrared_extraction.paths import resource_root

VERSION = 'field-facts-v1'
SYSTEM = {'Sample_ID', 'Device_ID', 'LIT_ID', 'Ingest_Date'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def contracts(root):
    result = {}
    for entry in read(root / 'contracts/schema/schema_index.json')['schemas']:
        result[f"{entry['domain']}.{entry['table']}"] = read(root / entry['path'])
    digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result, digest


def adapt_legacy(payload, evidence):
    """Import reviewed tables without upgrading inherited review assertions."""
    records = []
    for table, data in payload['tables'].items():
        if table.endswith('Quality_Tag_Provenance'):
            continue  # regenerated from accepted field facts
        for ix, row in enumerate(data['rows']):
            meta = data.get('row_metadata', [])
            meta = meta[ix] if ix < len(meta) else {}
            fields = []
            for name, value in row.items():
                if value is None:
                    continue
                support = meta.get('fields', {}).get(name, {})
                ids = support.get('evidence_ids', meta.get('source_evidence_ids', []))
                fields.append({'field': name, 'value': value, 'value_kind': 'scalar',
                               'normalization': {'method': 'legacy_import', 'verified': False},
                               'evidence': [{'evidence_id': e, 'quote': evidence.get(e, {}).get('text', '')} for e in ids],
                               'semantic_review': {'status': 'pending', 'reason': 'Inherited same-reader assertion lacks an explicit field-specific support decision.'}})
            records.append({'record_id': f'{table}:{ix + 1}', 'table': table,
                            'source_state': meta.get('source_state', 'unknown'),
                            'entity_role': meta.get('material_or_entity_role', 'unknown'),
                            'condition': {}, 'fields': fields})
    return {'protocol': VERSION, 'paper_id': payload['paper_id'], 'records': records,
            'unresolved': payload.get('unresolved', []), 'source_quality': payload.get('source_quality', {})}


def project(bundle, evidence, root):
    schemas, digest = contracts(root)
    tables = {k: {'domain': k.split('.')[0], 'table': k.split('.')[1],
                  'column_descriptions': {field: definition.get('description', '') for field, definition in s['properties'].items()},
                  'columns': list(s['properties']), 'rows': [], 'row_metadata': []} for k, s in schemas.items()}
    unresolved = list(bundle.get('unresolved', []))
    checks = []
    if bundle.get('protocol') != VERSION:
        raise ValueError('Unsupported fact protocol')
    seen = set()
    for record in bundle['records']:
        name, rid = record['table'], record['record_id']
        if name not in schemas or rid in seen:
            unresolved.append({'record': record, 'reason': 'unknown_table_or_duplicate_record'})
            continue
        seen.add(rid)
        row = dict.fromkeys(schemas[name]['properties'])
        metadata = {'record_id': rid, 'source_state': record.get('source_state', 'unknown'),
                    'entity_role': record.get('entity_role'), 'condition': record.get('condition', {}),
                    'publication_blocked': True, 'fields': {}}
        used = set()
        for fact in record['fields']:
            field, value = fact['field'], fact['value']
            reasons = []
            definition = schemas[name]['properties'].get(field)
            if field in used or definition is None:
                reasons.append('unknown_or_duplicate_field')
            used.add(field)
            if definition:
                types = definition.get('type', [])
                types = types if isinstance(types, list) else [types]
                valid = value is None and 'null' in types or any(
                    t == 'string' and isinstance(value, str) or
                    t == 'boolean' and isinstance(value, bool) or
                    t == 'integer' and isinstance(value, int) and not isinstance(value, bool) or
                    t == 'number' and isinstance(value, (float, int)) and not isinstance(value, bool)
                    for t in types)
                if not valid: reasons.append('type')
                if 'enum' in definition and value not in definition['enum']: reasons.append('cv')
            if fact.get('value_kind') != 'scalar': reasons.append('non_scalar_not_projectable')
            if isinstance(value, float) and not math.isfinite(value): reasons.append('non_finite_number')
            refs = fact.get('evidence', [])
            verified_refs = []
            for ref in refs:
                block = evidence.get(ref.get('evidence_id'))
                quote = ref.get('quote', '')
                if block and quote and quote in block.get('text', ''):
                    verified_refs.append(ref)
                else: reasons.append('invalid_evidence_or_quote')
            if field not in SYSTEM and not verified_refs: reasons.append('missing_evidence')
            review = fact.get('semantic_review', {})
            status = review.get('status', 'pending')
            if status in ('unsupported', 'contradicted', 'ambiguous'): reasons.append('semantic_' + status)
            # Merely claiming "supported" without owner/condition/reason is not a review.
            complete = status == 'supported' and all(review.get(k) for k in ('reason', 'owner_checked', 'condition_checked', 'field_meaning_checked'))
            support_status = 'system_generated' if field in SYSTEM else 'reviewed_supported' if complete else 'pending_semantic_review'
            checks.append({'record_id': rid, 'table': name, 'field': field,
                           'evidence_presence_verified': bool(verified_refs), 'support_status': support_status,
                           'issues': reasons})
            if reasons:
                unresolved.append({'record_id': rid, 'table': name, 'fact': fact, 'reason': reasons})
                continue
            row[field] = value
            metadata['fields'][field] = {**fact, 'support_status': support_status}
        if any(v is not None for v in row.values()):
            metadata['missing_required_fields'] = [field for field, definition in schemas[name]['properties'].items()
                                                   if definition.get('x-spec-required') and row.get(field) is None]
            metadata['source_evidence_ids'] = sorted({ref['evidence_id'] for fact in metadata['fields'].values()
                                                     for ref in fact.get('evidence', [])})
            tables[name]['rows'].append(row)
            tables[name]['row_metadata'].append(metadata)
    masters = {f: {r[f] for r in tables[t]['rows'] if r.get(f)} for f, t in
               [('Sample_ID', 'material.Sample_Master'), ('Device_ID', 'device.Device_Master')]}
    literature = {domain: {r['LIT_ID'] for r in tables[domain + '.Literature_Meta']['rows'] if r.get('LIT_ID')} for domain in ('material', 'device')}
    for name, t in tables.items():
        accepted, metas = [], []
        for row, meta in zip(t['rows'], t['row_metadata']):
            errors = [f'orphan_{f}' for f in masters if row.get(f) not in (None, '', 'NA') and row[f] not in masters[f]]
            if not name.endswith('Literature_Meta') and row.get('LIT_ID') and row['LIT_ID'] not in literature[name.split('.')[0]]:
                errors.append('orphan_LIT_ID')
            key = 'Device_ID' if name.startswith('device.') else 'Sample_ID'
            if not name.endswith('Literature_Meta') and not row.get(key): errors.append('missing_owner')
            if name.endswith('Literature_Meta') and not row.get('LIT_ID'): errors.append('missing_LIT_ID')
            if errors:
                unresolved.append({'table': name, 'row': row, 'metadata': meta, 'reason': errors})
            else: accepted.append(row); metas.append(meta)
        t['rows'], t['row_metadata'] = accepted, metas
    # A master rejected for a missing literature anchor cannot leave its children
    # accepted through the pre-filter master set. Resolve to a fixed point.
    changed = True
    while changed:
        changed = False
        live = {field: {row[field] for row in tables[name]['rows'] if row.get(field)}
                for field, name in [('Sample_ID', 'material.Sample_Master'), ('Device_ID', 'device.Device_Master')]}
        for name, table in tables.items():
            accepted, metas = [], []
            for row, meta in zip(table['rows'], table['row_metadata']):
                errors = [f'orphan_{field}_after_master_filter' for field in live
                          if row.get(field) not in (None, '', 'NA') and row[field] not in live[field]]
                if errors:
                    unresolved.append({'table': name, 'row': row, 'metadata': meta, 'reason': errors})
                    changed = True
                else:
                    accepted.append(row); metas.append(meta)
            table['rows'], table['row_metadata'] = accepted, metas
    # Rebuild provenance only for accepted candidates, including pending status.
    for name, table in list(tables.items()):
        if name.endswith(('Literature_Meta', 'Quality_Tag_Provenance')):
            continue
        domain = name.split('.')[0]
        target = tables[domain + '.Quality_Tag_Provenance']
        owner = 'Sample_ID' if domain == 'material' else 'Device_ID'
        for row, meta in zip(table['rows'], table['row_metadata']):
            for field, fact in meta['fields'].items():
                if field in SYSTEM: continue
                refs = fact.get('evidence', [])
                first = evidence[refs[0]['evidence_id']]
                values = {owner: row[owner], 'Field_Name': name.split('.')[1] + '.' + field,
                          'Source_Page': first.get('source_page'),
                          'Source_Locator': '; '.join(evidence[e['evidence_id']].get('source_locator', e['evidence_id']) for e in refs),
                          'Raw_Value': '\n\n'.join(e['quote'] for e in refs),
                          'Extracted_By': 'field_fact_gateway',
                          'Notes': 'Context excerpt, not exact raw scalar; support=' + fact['support_status']}
                target['rows'].append({f: values.get(f) for f in target['columns']})
                target['row_metadata'].append({'publication_blocked': True, 'support_status': fact['support_status'],
                                              'source_state': meta['source_state'],
                                              'source_evidence_ids': [ref['evidence_id'] for ref in refs],
                                              'parent_record_id': meta['record_id']})
    return {'paper_id': bundle['paper_id'], 'protocol': VERSION, 'contract_digest': digest,
            'publication_ready': False, 'source_quality': bundle.get('source_quality', {}),
            'tables': tables, 'unresolved': unresolved, 'field_support_checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--facts', required=True)
    parser.add_argument('--evidence', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--project-root', default=str(resource_root()))
    args = parser.parse_args()
    result = project(read(args.facts), read(args.evidence), Path(args.project_root))
    write(args.output, result)
    print(json.dumps({'tables': len(result['tables']), 'unresolved': len(result['unresolved'])}))


if __name__ == '__main__':
    main()
