"""Read-only, hash-bound head/adapter/reference comparison. Not a new accuracy Gate."""
import argparse
import ast
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess


FIELDS = ('behavior', 'target_id', 'target_lane', 'completion', 'speed')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def key(row):
    return row['cohort'], row['case_id']


def indexed(rows):
    result = {key(r): r for r in rows}
    if not rows or len(result) != len(rows):
        raise ValueError('empty cohort or duplicate cohort/case identity')
    return result


def argmax(values):
    if not values or any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise ValueError('invalid head values')
    return max(range(len(values)), key=values.__getitem__)


def head_projection(raw, request, vocab):
    length = argmax(raw['plan_length_logits'][0]) + 1
    steps = []
    specs = {'behavior_logits': (4, len(vocab['BEHAVIORS'])), 'target_pointer_logits': (4, 9),
        'target_lane_logits': (4, len(vocab['TARGET_LANES'])),
        'completion_type_logits': (4, len(vocab['COMPLETION_TYPES']))}
    if len(raw['plan_length_logits']) != 1 or len(raw['plan_length_logits'][0]) != 4:
        raise ValueError('plan-length shape changed')
    for name, (count, width) in specs.items():
        if len(raw[name]) != 1 or len(raw[name][0]) != count or any(len(r) != width for r in raw[name][0]):
            raise ValueError('head shape changed: ' + name)
    if len(raw['target_speed_mps']) != 1 or len(raw['target_speed_mps'][0]) != 4:
        raise ValueError('speed shape changed')
    for i in range(length):
        pointer = argmax(raw['target_pointer_logits'][0][i])
        targets = request['targets'][:8]
        target_id = None if pointer == 8 else targets[pointer]['target_id'] if pointer < len(targets) else 'INVALID_INPUT_POINTER'
        speed = raw['target_speed_mps'][0][i]
        if type(speed) not in (int, float) or not math.isfinite(speed):
            raise ValueError('non-finite speed')
        lane = vocab['TARGET_LANES'][argmax(raw['target_lane_logits'][0][i])]
        steps.append(dict(behavior=vocab['BEHAVIORS'][argmax(raw['behavior_logits'][0][i])],
            target_id=target_id, target_lane=None if lane == 'NONE' else lane,
            completion=vocab['COMPLETION_TYPES'][argmax(raw['completion_type_logits'][0][i])], speed=speed))
    return steps


def plan_projection(plan):
    return [dict(behavior=s.get('behavior'), target_id=(s.get('target') or {}).get('target_id'),
        target_lane=(s.get('target') or {}).get('target_lane'),
        completion=(s.get('completion') or {}).get('type'), speed=(s.get('target') or {}).get('target_speed_mps'))
        for s in plan['steps']]


def compare(reference, actual):
    # Teacher-null speed is unsupervised, just as in the training mask. Missing required speed is a failure.
    checks = dict(step_count=len(reference) == len(actual))
    differences = []
    for field in FIELDS:
        equal = len(reference) == len(actual)
        for i, gold in enumerate(reference):
            if i >= len(actual):
                equal = False
                continue
            expected, observed = gold[field], actual[i][field]
            match = (expected is None or (type(observed) in (int, float)
                and math.isfinite(observed) and abs(expected - observed) <= 0.5)) if field == 'speed' else expected == observed
            if not match:
                differences.append(dict(step=i + 1, field=field, reference=expected, observed=observed))
                equal = False
        checks[field] = equal
    return dict(checks=checks, differences=differences, projected_match=all(checks.values()))


def compare_layers(cases, raw_rows, students, teachers, vocab):
    cases, raw_rows, students, teachers = map(indexed, (cases, raw_rows, students, teachers))
    if not (set(cases) == set(raw_rows) == set(students) == set(teachers)):
        raise ValueError('cohort coverage differs; failures may not disappear from denominator')
    ledger = []
    for identity, case in cases.items():
        raw, student, teacher = raw_rows[identity], students[identity], teachers[identity]
        for row in (raw, student, teacher):
            if row['sample_id'] != case['sample_id'] or any(row[f] != case['request'][f] for f in ('request_id', 'command_id')):
                raise ValueError('request/sample identity mismatch')
        if student['rgb_sha256'] != case['rgb_sha256']:
            raise ValueError('RGB identity mismatch')
        if canonical(teacher['prediction']) != canonical(case['teacher_plan']):
            raise ValueError('stored Teacher reference changed')
        reference = plan_projection(teacher['prediction'])
        heads = head_projection(raw['raw_outputs'], case['request'], vocab)
        decoded = plan_projection(student['prediction']) if student['status'] == 'SUCCESS' else []
        h, a = compare(reference, heads), compare(reference, decoded)
        state = ('AGREE_ON_PROJECTED_FIELDS' if h['projected_match'] and a['projected_match'] else
            'ADAPTER_REFERENCE_DIFFERENCE_FIRST' if h['projected_match'] else
            'HEAD_DIFFERENCE_ADAPTER_RECOVERED' if a['projected_match'] else 'HEAD_DIFFERENCE_REMAINS')
        issues = []
        targets = {t['target_id'] for t in case['request']['targets'][:8]}
        if any(s['target_id'] is not None and s['target_id'] not in targets for s in reference):
            issues.append('REFERENCE_TARGET_OUTSIDE_STUDENT_INPUT')
        if len(reference) > 4:
            issues.append('REFERENCE_PLAN_EXCEEDS_FOUR_STEPS')
        ledger.append(dict(cohort=identity[0], case_id=identity[1], sample_id=case['sample_id'],
            request_sha256=digest(canonical(case['request']).encode()), rgb_sha256=case['rgb_sha256'],
            source_text=case['request']['source_text'], text_exceeds_32=len(case['request']['source_text']) > 32,
            request_context={f: case['request'].get(f) for f in ('constraints', 'command_hint', 'scene_capabilities', 'routing')},
            reference=reference, raw_head_projection=heads, adapter_projection=decoded,
            head_comparison=h, adapter_comparison=a, first_observed_difference=state,
            input_coverage_issues=issues, execution='NOT_OBSERVED_IN_OFFLINE_REPLAY',
            note='First observable difference, not proof of blame. Adapter safety/representation changes may be intentional.'))
    return ledger


class GitEvidence:
    def __init__(self, root, commit):
        if not re.fullmatch('[0-9a-f]{40}', commit):
            raise ValueError('pin a complete immutable evidence commit')
        self.root, self.commit, self.receipts = root, commit, {}
        entries = self.git('ls-tree', '-rz', commit).split(b'\0')
        self.index = {p.decode(): m.decode().split()[2] for e in entries if e for m, p in [e.split(b'\t', 1)]}

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root)

    def read(self, path, expected=None):
        # Read by blob ID: Windows cannot stat some of the long Unicode release paths.
        data = self.git('cat-file', 'blob', self.index[path])
        if expected is not None and digest(data) != expected:
            raise ValueError('evidence hash mismatch: ' + path)
        self.receipts[path] = dict(git_blob=self.index[path], sha256=digest(data), bytes=len(data))
        return data

    def bound_source(self, binding):
        suffix = '/'.join(p for p in binding['path'].replace('\\', '/').split('/') if p)
        original = suffix.split('/source/', 1)[-1]
        matches = [p for p in self.index if p.endswith(suffix) or p == original]
        for path in sorted(matches):
            data = self.git('cat-file', 'blob', self.index[path])
            if digest(data) == binding['sha256']:
                return self.read(path, binding['sha256'])
        local = (self.root / original).resolve()
        if local.is_relative_to(self.root.resolve()) and local.is_file():
            data = local.read_bytes()
            if digest(data) == binding['sha256']:
                self.receipts['local:' + original] = dict(path=str(local), sha256=digest(data), bytes=len(data),
                    identity='EXACT_MANIFEST_BOUND_BYTES_NOT_ASSUMED_CURRENT_GIT_VERSION')
                return data
        raise ValueError('hash-bound source unavailable: ' + suffix)


def rows(data):
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def summarize(ledger):
    speed = Counter()
    behavior_changes, dropped_targets = Counter(), Counter()
    for row in ledger:
        for i, gold in enumerate(row['reference']):
            if i >= len(row['adapter_projection']):
                speed['missing_entire_step'] += 1
                continue
            actual = row['adapter_projection'][i]
            raw = row['raw_head_projection'][i] if i < len(row['raw_head_projection']) else None
            if raw and raw['behavior'] != actual['behavior']:
                behavior_changes[raw['behavior'] + '->' + actual['behavior']] += 1
            if gold['target_id'] is not None and actual['target_id'] is None:
                dropped_targets[actual['behavior']] += 1
            if gold['speed'] is None:
                continue
            speed['reference_numeric_steps'] += 1
            if actual['speed'] is None:
                speed['adapter_missing_numeric_steps'] += 1
                if gold['speed'] == 0 and actual['behavior'] in ('STOP', 'HOLD', 'PULL_OVER'):
                    speed['zero_speed_stop_representation_difference'] += 1
                elif gold['speed'] > 0:
                    speed['positive_reference_speed_adapter_null'] += 1
                continue
            speed['both_numeric_steps'] += 1
            delta = abs(actual['speed'] - gold['speed'])
            speed['absolute_error_sum'] += delta
            speed['within_0p5_mps_steps'] += delta <= 0.5
    speed['mae_on_both_numeric_only'] = (speed['absolute_error_sum'] / speed['both_numeric_steps']
        if speed['both_numeric_steps'] else None)
    discrete = ('step_count', 'behavior', 'target_id', 'target_lane', 'completion')
    return dict(cases=len(ledger), first_observed_difference=dict(Counter(r['first_observed_difference'] for r in ledger)),
        head_matching_cases={f: sum(r['head_comparison']['checks'][f] for r in ledger) for f in ('step_count', *FIELDS)},
        adapter_matching_cases={f: sum(r['adapter_comparison']['checks'][f] for r in ledger) for f in ('step_count', *FIELDS)},
        adapter_projected_match=sum(r['adapter_comparison']['projected_match'] for r in ledger),
        head_discrete_projection_match=sum(all(r['head_comparison']['checks'][f] for f in discrete) for r in ledger),
        adapter_discrete_projection_match=sum(all(r['adapter_comparison']['checks'][f] for f in discrete) for r in ledger),
        speed_step_accounting=dict(speed), raw_to_adapter_behavior_changes=dict(behavior_changes),
        reference_target_dropped_by_adapter_behavior=dict(dropped_targets),
        input_coverage_issues=dict(Counter(i for r in ledger for i in r['input_coverage_issues'])),
        text_over_32_cases=sum(r['text_exceeds_32'] for r in ledger))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-commit', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    out = args.output.resolve()
    if not out.is_relative_to((root / 'artifacts').resolve()) or out == root / 'artifacts' or out.exists():
        raise ValueError('use a new output directory inside this workspace artifacts')
    evidence = GitEvidence(root, args.evidence_commit)
    runs, ledgers, manifests = {}, {}, {}
    vocab = None
    for variant, expected_model in [('fp32', '681a5d4bf16ba61741ef0e559649c43c041de649eef3e8e6f0b6285beaab4286'),
        ('full_int8', '275dce5c426fff85a0375eb286fc67febac8d835c1e36fe15b0fbd707cf836c3')]:
        paths = [p for p in evidence.index if '/offline850_new_cpu_' + variant + '_' in p and p.endswith('/run_manifest.json')]
        if len(paths) != 1:
            raise ValueError('ambiguous replay version')
        base = paths[0].rsplit('/', 1)[0]
        manifest = json.loads(evidence.read(paths[0]))
        if manifest['model']['sha256'] != expected_model or manifest['status'] != 'COMPLETED' or manifest['cases'] != 850:
            raise ValueError('unexpected model or replay completion')
        manifests[variant] = manifest
        loaded = {name: rows(evidence.read(base + '/' + name, item['sha256']))
            for name, item in manifest['output_bindings'].items()}
        cases = []
        for path, binding in manifest['source_bindings'].items():
            if path.endswith('cases.jsonl'):
                for case in rows(evidence.bound_source(binding)):
                    case['cohort'] = re.split(r'[\\/]+', path)[-2]
                    cases.append(case)
            elif path.endswith(('preprocess.py', 'student_adapter.py', 'contract.py')):
                source = evidence.bound_source(binding)
                if path.endswith('/contract.py') or path.endswith('\\contract.py'):
                    tree = ast.parse(source)
                    vocab = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                        and isinstance(n.targets[0], ast.Name) and n.targets[0].id in ('BEHAVIORS', 'TARGET_LANES', 'COMPLETION_TYPES')}
        ledgers[variant] = compare_layers(cases, loaded['raw_outputs.jsonl'], loaded['student_predictions.jsonl'],
            loaded['teacher_reference_predictions.jsonl'], vocab)
        if len(ledgers[variant]) != manifest['cases']:
            raise ValueError('manifest case denominator changed')
        runs[variant] = summarize(ledgers[variant])
    shared_bindings = [{p: b for p, b in m['source_bindings'].items() if p != m['model']['path']}
        for m in (manifests['fp32'], manifests['full_int8'])]
    if shared_bindings[0] != shared_bindings[1]:
        raise ValueError('FP32 and INT8 source/input bindings differ')
    a, b = indexed(ledgers['fp32']), indexed(ledgers['full_int8'])
    if set(a) != set(b) or any(a[k]['request_sha256'] != b[k]['request_sha256'] for k in a):
        raise ValueError('paired input requests differ')
    changed = [dict(cohort=k[0], case_id=k[1], fp32=a[k]['adapter_projection'], int8=b[k]['adapter_projection'])
        for k in a if canonical(a[k]['adapter_projection']) != canonical(b[k]['adapter_projection'])]
    regressions = {f: [list(k) for k in a if a[k]['adapter_comparison']['checks'][f]
        and not b[k]['adapter_comparison']['checks'][f]] for f in ('step_count', *FIELDS)}
    gains = {f: [list(k) for k in a if not a[k]['adapter_comparison']['checks'][f]
        and b[k]['adapter_comparison']['checks'][f]] for f in ('step_count', *FIELDS)}
    suites = [json.loads(evidence.read('challenge/hil/evidence/v31_fp32_int8_20261008/' + n))
        for n in ('01_suite_full83_fp32_v31.json', '02_suite_full83_int8.json')]
    execution = dict(runs=[s['runs'] for s in suites], passed=[s['passed'] for s in suites],
        failed_scenarios=suites[0]['failed_scenarios'],
        symptom_counts_overlap=dict(Counter(k for s in suites[0]['failed_scenarios']
            for k in s['failed_keys'] + s['extension_failed_keys'])),
        attribution='EVIDENCE_GAP: aggregate scenario failures cannot be joined to these offline requests or attributed to a head/adapter.',
        same_input_as_offline_replay=False)
    report = dict(scope='EXISTING_OBSERVED_VALIDATION_DIAGNOSTIC_NOT_NEW_TEST_OR_GATE', evidence_commit=args.evidence_commit,
        replay_identities={v: dict(run_id=m['run_id'], model=m['model'], providers=m['providers'],
            cases=m['cases'], cohorts=m['cohorts']) for v, m in manifests.items()},
        evidence_limits=dict(model_files_rehashed_this_audit=False, actual_input_tensor_hashes_available=False,
            rgb_bytes_rehashed_this_audit=False, input_and_output_source_manifests_verified=True),
        definitions=dict(reference='Stored Teacher plan, not independent ground truth or newly rerun Teacher.',
            raw='Unmasked argmax projections, no Adapter safety/compatibility rules.',
            adapter='Stored decoded plan, not a newly rerun Adapter.',
            fields=list(FIELDS), speed_tolerance_mps=0.5, teacher_null_speed='UNSUPERVISED_NOT_REQUIRED',
            missing_required_speed='FAIL_KEEP_DENOMINATOR', lane='Literal except raw NONE index maps to null, as in label encoder.',
            projected_match='Only selected fields and step count; not full plan equivalence.'),
        runs=runs, quantization_regression_case_ids=regressions,
        quantization_gain_case_ids=gains,
        quantization_numeric_projection_changed_cases=len(changed), closed_loop=execution,
        new_inference=False, training=False, labels_changed=False, scorer_changed=False, formal_gate_passed=False)
    out.mkdir(parents=True)
    for variant, ledger in ledgers.items():
        (out / (variant + '_layers.jsonl')).write_text(''.join(canonical(r) + '\n' for r in ledger), encoding='utf-8')
    (out / 'quantization_changes.jsonl').write_text(''.join(canonical(r) + '\n' for r in changed), encoding='utf-8')
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    receipt = dict(inputs=evidence.receipts, implementation_sha256=digest(Path(__file__).read_bytes()),
        outputs={p.name: digest(p.read_bytes()) for p in out.iterdir()})
    (out / 'artifact_manifest.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(runs=runs, quantization_regressions={k: len(v) for k, v in regressions.items()},
        closed_loop_runs=execution['runs'], closed_loop_passed=execution['passed'], output=str(out)), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
