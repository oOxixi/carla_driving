import copy

import pytest

from challenge.hil.carla.join_layer_trace import join_one
from challenge.hil.carla.layer_trace import json_sha


def inputs():
    request = dict(request_id='unit-req', command_id='reused-command', rgb_ref='/resolved/image.jpg')
    plan = dict(plan_id='unit-plan', steps=[])
    trace = dict(service_run_id='unit-service', request_id='unit-req', command_id='reused-command',
        plan_id='unit-plan', adapter_plan_sha256=json_sha(plan), request_sha256=json_sha(request),
        frame_id=7, raw_outputs_sha256='raw', input_bundle_sha256='inputs', model_sha256='model')
    service = dict(layer_trace=trace, student_request=request, plan=plan)
    original = request | {'rgb_ref':'relative/image.jpg'}
    routing = dict(record_type='canonical_routing', run_id='unit-exec', payload=dict(orchestration=dict(
        model_request=original, disposition='SLOW_READY', compiled_plan={'plan_id':'unit-plan',
            'steps':[{'step_id':'step-1'}]})))
    return service, [routing], [], 'unit-service'


def test_join_is_request_bound_not_merely_command_bound():
    values = inputs()
    assert join_one(*values)['status']=='SAME_REQUEST_JOINED'
    assert join_one(values[0], [], [], values[3])['status']=='NO_MATCHING_EXECUTION_REQUEST'
    wrong = copy.deepcopy(values)
    wrong[1][0]['payload']['orchestration']['model_request']['request_id']='other-request'
    assert join_one(*wrong)['status']=='NO_MATCHING_EXECUTION_REQUEST'


def test_compiled_command_frames_are_joined_without_accepting_other_commands():
    values = inputs()
    values[1].extend([dict(record_type='frame', run_id='unit-exec', command_id=command, safety={'reason':'NONE'})
        for command in ('qwen-step-reused-command-step-1', 'other-command')])
    result = join_one(*values)
    assert result['command_scoped_frame_count']==1
    assert result['same_execution_run_frame_count']==2 and result['safety_reasons']=={'NONE':1}


@pytest.mark.parametrize('change', ['request', 'plan', 'run', 'compiled'])
def test_mismatches_fail_instead_of_guessing_a_join(change):
    values = inputs()
    if change=='request':
        values[1][0]['payload']['orchestration']['model_request']['source_text']='changed'
    elif change=='plan':
        values[0]['plan']['steps'].append({'behavior':'STOP'})
    elif change=='run':
        other=copy.deepcopy(values[1][0]); other['run_id']='other-exec'; values[1].append(other)
    else:
        values[1][0]['payload']['orchestration']['compiled_plan']['plan_id']='other-plan'
    with pytest.raises(ValueError):
        join_one(*values)
