import copy

import pytest

from challenge.benchmark.layer_diagnostic import compare, compare_layers, head_projection, indexed


VOCAB = {'BEHAVIORS': ('KEEP_LANE', 'STOP'), 'TARGET_LANES': ('CURRENT', 'NONE'),
         'COMPLETION_TYPES': ('STOPPED', 'HOLD_FRAMES')}


def fixture():
    request = dict(request_id='unit-request', command_id='unit-command', targets=[], source_text='UNIT_STOP')
    plan = {'steps': [dict(behavior='STOP', target=dict(target_id=None, target_lane='CURRENT', target_speed_mps=0.0),
                           completion={'type': 'STOPPED'})]}
    base = dict(cohort='UNIT_ONLY', case_id='unit-case', sample_id='unit-sample',
                request_id='unit-request', command_id='unit-command')
    case = base | dict(request=request, rgb_sha256='unit-rgb', teacher_plan=copy.deepcopy(plan))
    raw = dict(plan_length_logits=[[9, 0, 0, 0]], behavior_logits=[[[0, 9]] * 4],
        target_pointer_logits=[[[0] * 8 + [9]] * 4], target_lane_logits=[[[9, 0]] * 4],
        target_speed_mps=[[0.0] * 4], completion_type_logits=[[[9, 0]] * 4])
    return case, base | {'raw_outputs': raw}, base | dict(status='SUCCESS', prediction=copy.deepcopy(plan),
        rgb_sha256='unit-rgb'), base | {'prediction': copy.deepcopy(plan)}


def run(items):
    return compare_layers(*[[v] for v in items], VOCAB)[0]


def test_layers_do_not_mutate_evidence_and_do_not_call_agreement_accuracy():
    data = fixture()
    before = copy.deepcopy(data)
    result = run(data)
    assert data == before
    assert result['first_observed_difference'] == 'AGREE_ON_PROJECTED_FIELDS'
    assert result['execution'] == 'NOT_OBSERVED_IN_OFFLINE_REPLAY'


def test_missing_speed_is_failure_but_teacher_null_is_unsupervised():
    _, _, student, teacher = fixture()
    from challenge.benchmark.layer_diagnostic import plan_projection
    a, b = plan_projection(teacher['prediction']), plan_projection(student['prediction'])
    b[0]['speed'] = None
    assert compare(a, b)['checks']['speed'] is False
    a[0]['speed'] = None
    assert compare(a, b)['checks']['speed'] is True
    assert compare(a, [])['checks']['step_count'] is False
    assert compare(a, b + b)['projected_match'] is False


def test_adapter_difference_is_not_automatically_an_adapter_bug():
    data = fixture()
    data[2]['prediction']['steps'][0]['target']['target_speed_mps'] = None
    assert run(data)['first_observed_difference'] == 'ADAPTER_REFERENCE_DIFFERENCE_FIRST'


def test_model_error_and_adapter_recovery_are_separate():
    data = fixture()
    data[1]['raw_outputs']['behavior_logits'][0][0] = [9, 0]
    assert run(data)['first_observed_difference'] == 'HEAD_DIFFERENCE_ADAPTER_RECOVERED'
    data[2]['prediction']['steps'][0]['behavior'] = 'KEEP_LANE'
    assert run(data)['first_observed_difference'] == 'HEAD_DIFFERENCE_REMAINS'


@pytest.mark.parametrize('failure', ['rgb', 'sample', 'request', 'teacher', 'status'])
def test_identity_or_reference_mismatch_fails_closed_and_failed_status_counts(failure):
    data = fixture()
    if failure == 'rgb':
        data[2]['rgb_sha256'] = 'wrong'
    elif failure == 'sample':
        data[1]['sample_id'] = 'wrong'
    elif failure == 'request':
        data[2]['request_id'] = 'wrong'
    elif failure == 'teacher':
        data[3]['prediction']['steps'][0]['behavior'] = 'KEEP_LANE'
    else:
        data[2]['status'] = 'ERROR'
        assert run(data)['adapter_comparison']['projected_match'] is False
        return
    with pytest.raises(ValueError):
        run(data)


def test_duplicates_and_nonfinite_logits_are_rejected():
    data = fixture()
    with pytest.raises(ValueError):
        indexed([data[0], data[0]])
    data[1]['raw_outputs']['behavior_logits'][0][0][0] = float('nan')
    with pytest.raises(ValueError):
        head_projection(data[1]['raw_outputs'], data[0]['request'], VOCAB)


def test_out_of_input_teacher_target_is_not_silently_replaced_by_none():
    data = fixture()
    for row in (data[0]['teacher_plan'], data[3]['prediction']):
        row['steps'][0]['target']['target_id'] = 'unit-unavailable'
    assert run(data)['input_coverage_issues'] == ['REFERENCE_TARGET_OUTSIDE_STUDENT_INPUT']


def test_bound_local_snapshot_is_accepted_only_with_exact_bytes(tmp_path):
    from challenge.benchmark.layer_diagnostic import GitEvidence, digest
    evidence = GitEvidence.__new__(GitEvidence)
    evidence.root, evidence.index, evidence.receipts = tmp_path, {}, {}
    path = tmp_path / 'case.json'
    path.write_bytes(b'EXACT_UNIT_ONLY_BYTES')
    binding = dict(path='package\\source\\case.json', sha256=digest(path.read_bytes()))
    assert evidence.bound_source(binding) == path.read_bytes()
    assert evidence.receipts['local:case.json']['sha256'] == binding['sha256']
    path.write_bytes(b'CHANGED')
    with pytest.raises(ValueError, match='hash-bound source unavailable'):
        evidence.bound_source(binding)


def test_speed_mae_denominator_excludes_missing_values_but_reports_them():
    from challenge.benchmark.layer_diagnostic import summarize
    row = run(fixture())
    row['reference'][0]['speed'] = 2.0
    row['adapter_projection'][0]['speed'] = 3.0
    missing = copy.deepcopy(row)
    missing['adapter_projection'][0]['speed'] = None
    report = summarize([row, missing])['speed_step_accounting']
    assert report['reference_numeric_steps'] == 2
    assert report['both_numeric_steps'] == report['adapter_missing_numeric_steps'] == 1
    assert report['mae_on_both_numeric_only'] == 1.0
    assert report['within_0p5_mps_steps'] == 0
