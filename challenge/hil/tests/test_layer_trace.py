import copy
import struct

import pytest

from challenge.hil.carla.layer_trace import json_sha, snapshot


class UnitArray:
    shape = (1, 2)
    dtype = 'float32'

    def __init__(self, values):
        self.values = values

    def tobytes(self, order):
        assert order == 'C'
        return struct.pack('<2f', *self.values)

    def tolist(self):
        return [self.values[:]]


def test_trace_binds_actual_values_and_does_not_change_request_or_plan():
    request = dict(request_id='UNIT_REQ', command_id='UNIT_CMD', scene_summary={'frame_id': 7})
    plan = dict(plan_id='UNIT_PLAN', steps=[{'behavior': 'STOP'}])
    before = copy.deepcopy((request, plan))
    feed = {'state': UnitArray([1.0, 2.0])}
    raw = {'unit_logits': UnitArray([3.0, 4.0])}
    record = snapshot(run_id='UNIT_RUN', model_sha256='unit', request=request, feed=feed, raw=raw,
        plan=plan, timing={'received': 1, 'inference_started': 2, 'inference_finished': 3, 'adapter_finished': 4})
    assert (request, plan) == before
    assert record['frame_id'] == 7 and record['raw_outputs']['unit_logits'] == [[3, 4]]
    assert record['adapter_plan_sha256'] == json_sha(plan)
    feed['state'].values[0] = 9.0
    changed = snapshot(run_id='UNIT_RUN', model_sha256='unit', request=request, feed=feed, raw=raw,
        plan=plan, timing={})
    assert changed['input_bundle_sha256'] != record['input_bundle_sha256']
    assert record['teacher_reference'] == 'NOT_GENERATED_IN_THIS_LIVE_REQUEST'


def test_nonfinite_head_is_not_serialized_as_valid_evidence():
    with pytest.raises(ValueError):
        snapshot(run_id='unit', model_sha256='unit', request={'request_id': 'r', 'command_id': 'c'},
            feed={}, raw={'invalid': UnitArray([float('nan'), 0])}, plan={'plan_id': 'p'}, timing={})
