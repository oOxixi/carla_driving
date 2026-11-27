"""Diagnostic-only observation of one real inference; no output repair or safety decisions."""
import hashlib
import json


def json_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def snapshot(*, run_id, model_sha256, request, feed, raw, plan, timing):
    inputs = {name: dict(shape=list(value.shape), dtype=str(value.dtype),
        sha256=hashlib.sha256(value.tobytes(order='C')).hexdigest()) for name, value in feed.items()}
    outputs = {name: value.tolist() for name, value in raw.items()}
    record = dict(scope='SAME_REQUEST_OBSERVATION_NOT_GATE_OR_TEACHER_TRUTH', service_run_id=run_id,
        request_id=request['request_id'], command_id=request['command_id'], plan_id=plan['plan_id'],
        frame_id=request.get('scene_summary', {}).get('frame_id'), model_sha256=model_sha256,
        request_sha256=json_sha(request), inputs=inputs, input_bundle_sha256=json_sha(inputs),
        raw_outputs=outputs, raw_outputs_sha256=json_sha(outputs),
        adapter_plan_sha256=json_sha(plan), timing_ns=timing,
        teacher_reference='NOT_GENERATED_IN_THIS_LIVE_REQUEST', training=False)
    json_sha(record)
    return record
