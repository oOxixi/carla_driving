"""Materialize a diagnostic ONNX from exact candidate weights and prove trace parity."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    expected = '7f379c78c170228713e3d91b8e2eabd04172010ae0ed0b8cf71afe291fe6e805'
    if sha(args.weights) != expected or args.output.exists():
        raise ValueError('wrong weights or output already exists')
    import numpy as np
    import onnx
    import onnxruntime as ort
    import torch
    from PIL import Image
    from challenge.student.model import StudentPlannerV0
    from challenge.student.contract import OUTPUT_NAMES
    from challenge.export.export_onnx import StudentOnnxExportWrapper
    from .student_action_service import StudentDecisionEngine
    torch.set_num_threads(1)
    model = StudentPlannerV0().eval()
    model.load_state_dict(torch.load(args.weights, map_location='cpu', weights_only=True))
    wrapper = StudentOnnxExportWrapper(model).eval()
    args.output.mkdir(parents=True)
    path = args.output / 'diagnostic_fp32.onnx'
    inputs = tuple(torch.zeros(s) for s in model.contract.input_shapes.values())
    torch.onnx.export(wrapper, inputs, str(path), input_names=list(model.contract.input_shapes),
        output_names=list(OUTPUT_NAMES), opset_version=17, do_constant_folding=True, dynamic_axes=None)
    graph = onnx.load(path)
    onnx.helper.set_model_props(graph, dict(source_weights_sha256=expected, scope='DIAGNOSTIC_ONLY_NOT_FORMAL_GATE',
        source_git_sha=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()))
    onnx.checker.check_model(graph)
    onnx.save(graph, path)
    session = ort.InferenceSession(str(path), providers=['CPUExecutionProvider'])
    errors = []
    for seed in range(3):
        torch.manual_seed(seed)
        tensors = tuple(torch.rand(s) for s in model.contract.input_shapes.values())
        with torch.inference_mode():
            gold = wrapper(*tensors)
        actual = session.run(list(OUTPUT_NAMES), dict(zip(model.contract.input_shapes,
            [t.numpy() for t in tensors])))
        for reference, observed in zip(gold, actual):
            np.testing.assert_allclose(reference.numpy(), observed, atol=1e-4, rtol=1e-4)
            errors.append(float(np.abs(reference.numpy() - observed).max()))
    image = args.output / 'unit_parity_rgb.jpg'
    Image.new('RGB', (224, 224), (70, 90, 110)).save(image)
    now = time.monotonic_ns()
    request = dict(schema_version='1.0', request_id='UNIT_TRACE_PARITY', command_id='UNIT_COMMAND',
        created_at_ns=now, deadline_ns=now+30_000_000_000, source_text='UNIT trace parity only', rgb_ref=str(image),
        targets=[], command_hint={'intent': 'KEEP_LANE', 'target_speed_mps': 5.0},
        constraints=dict(allowed_behaviors=['KEEP_LANE', 'STOP', 'SET_SPEED', 'SLOW_DOWN'], must_stop=False,
            speed_limit_mps=8.333333333333334, max_target_speed_mps=8.333333333333334),
        scene_summary=dict(traffic_light='GREEN', risk_level='LOW', ttc_s=12.0, frame_id=0),
        scene_capabilities=dict(route_available=True, left_lane_exists=False, right_lane_exists=False,
            left_gap_safe=False, right_gap_safe=False, available_lanes=['CURRENT']),
        routing=dict(disposition='QWEN_PLAN', reasons=['UNIT_ONLY'], score=0, safe_wait_behavior='KEEP_LANE_LIMITED'))
    left = StudentDecisionEngine(path, image_dir=args.output / 'images', layer_trace=False)
    right = StudentDecisionEngine(path, image_dir=args.output / 'images', layer_trace=True)
    a = left.decide(request, None, request['request_id'])
    b = right.decide(request, None, request['request_id'])
    assert a['plan'] == b['plan'] and 'layer_trace' not in a
    assert len(b['layer_trace']['raw_outputs']) == 10 and len(b['layer_trace']['inputs']) == 4
    report = dict(scope='CANDIDATE_REEXPORT_AND_SYNTHETIC_PARITY_ONLY', weights_sha256=expected,
        onnx_sha256=sha(path), original_a2_onnx_bytes_reproduced=False, torch_onnx_max_error=max(errors),
        comparisons=30, trace_on_off_plan_identical=True, actual_live_cases=0,
        unit_request_with_trace=b, source_git_sha=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip())
    (args.output / 'preflight.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='unit_request_with_trace'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
