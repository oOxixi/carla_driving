"""Join a live service trace to same-run canonical routing, feedback and frame records."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from .layer_trace import json_sha


def json_rows(path):
    values = []
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            values.append(item)
    return values


def join_one(service, evidence, console, service_run_id):
    trace = service.get('layer_trace')
    if not trace or trace['service_run_id'] != service_run_id:
        raise ValueError('missing or wrong live trace identity')
    request, plan = service['student_request'], service['plan']
    if (trace['request_id'] != request['request_id'] or trace['command_id'] != request['command_id']
            or trace['plan_id'] != plan['plan_id'] or trace['adapter_plan_sha256'] != json_sha(plan)
            or trace['request_sha256'] != json_sha(request)):
        raise ValueError('service trace payload changed')
    routing = [r for r in evidence if r.get('record_type') == 'canonical_routing'
        and ((r.get('payload') or {}).get('orchestration') or {}).get('model_request', {})
        and r['payload']['orchestration']['model_request'].get('request_id') == request['request_id']]
    if not routing:
        return dict(request_id=request['request_id'], status='NO_MATCHING_EXECUTION_REQUEST')
    run_ids = {r['run_id'] for r in routing}
    if len(run_ids) != 1:
        raise ValueError('request ID spans different execution runs')
    for row in routing:
        original = row['payload']['orchestration']['model_request']
        if {k:v for k,v in original.items() if k != 'rgb_ref'} != {k:v for k,v in request.items() if k != 'rgb_ref'}:
            raise ValueError('execution and service requests differ beyond relocated RGB path')
    compiled = [r['payload']['orchestration']['compiled_plan'] for r in routing
        if r['payload']['orchestration'].get('compiled_plan')]
    if any(p['plan_id'] != plan['plan_id'] for p in compiled):
        raise ValueError('compiled plan identity differs')
    run_id = next(iter(run_ids))
    feedback = [r['feedback'] for r in evidence if r.get('run_id') == run_id and r.get('record_type') == 'feedback'
        and r['feedback'].get('command_id') == request['command_id']]
    frame_commands = {request['command_id']} | {
        f"qwen-step-{request['command_id']}-{s['step_id']}" for p in compiled for s in p.get('steps', [])}
    run_frames = [r for r in evidence if r.get('run_id') == run_id and r.get('record_type') == 'frame']
    frames = [r for r in run_frames if r.get('command_id') in frame_commands]
    events = [r for r in console if r.get('plan_id') == plan['plan_id']]
    return dict(request_id=request['request_id'], command_id=request['command_id'], plan_id=plan['plan_id'],
        service_run_id=service_run_id, execution_run_id=run_id, frame_id=trace['frame_id'],
        status='SAME_REQUEST_JOINED', raw_head_output_sha256=trace['raw_outputs_sha256'],
        actual_input_bundle_sha256=trace['input_bundle_sha256'],
        model_sha256=trace['model_sha256'], input_checks='IDENTICAL_REQUEST_EXCEPT_RGB_PATH',
        request_context=request, adapter_plan=plan, compiled_plans=compiled,
        routing_dispositions=list(dict.fromkeys(r['payload']['orchestration'].get('disposition') for r in routing)),
        feedback=feedback, plan_events=events, command_scoped_frame_count=len(frames),
        compiled_frame_command_ids=sorted(frame_commands), same_execution_run_frame_count=len(run_frames),
        same_run_control_tail=[dict(frame=r.get('frame'), command_id=r.get('command_id'), speed_mps=r.get('speed_mps'),
            longitudinal=r.get('longitudinal'), final_control=r.get('final_control'), safety=r.get('safety'))
            for r in run_frames[-5:]],
        terminal_events=[r for r in events if r.get('record_type')=='qwen_terminal'],
        safety_reasons=dict(Counter(str(r.get('safety_reason',
            (r.get('safety') or {}).get('reason', 'UNRECORDED'))) for r in frames)),
        teacher_comparison='NOT_AVAILABLE_FOR_THIS_LIVE_REQUEST')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('never overwrite trace analysis')
    report = json.loads((args.run_dir / 'report.json').read_text())
    service = json_rows(args.run_dir / 'service/student_decisions.jsonl')
    joined, seen, inputs = [], set(), {}
    for case in report['cases']:
        # Keep original absolute paths as provenance, but allow the evidence directory to be transferred.
        directory = args.run_dir / Path(case['scenario']).stem
        evidence = []
        for path in (directory / 'logs').glob('*.jsonl'):
            evidence.extend(json_rows(path))
            inputs[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        console = json_rows(directory / 'console.log')
        request_ids = {r['payload']['orchestration']['model_request']['request_id'] for r in evidence
            if r.get('record_type')=='canonical_routing' and r.get('payload', {}).get('orchestration')
            and r['payload']['orchestration'].get('model_request')}
        selected = [s for s in service if s.get('request_id') in request_ids]
        for s in selected:
            if s['request_id'] in seen:
                raise ValueError('same request matched multiple cases')
            seen.add(s['request_id'])
            joined.append(dict(scenario=case['scenario'], **join_one(s, evidence, console, report['service_run_id'])))
    payload = dict(scope='SAME_RUN_TRACE_JOIN_NOT_FORMAL_GATE', joined=joined,
        service_success_records=sum('layer_trace' in s for s in service),
        unmatched_service_request_ids=[s.get('request_id') for s in service if s.get('request_id') not in seen],
        run_report=report, evidence_sha256=inputs)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(joined=len(joined), unmatched=len(payload['unmatched_service_request_ids']),
        cases=len(report['cases']), output=str(args.output)), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
