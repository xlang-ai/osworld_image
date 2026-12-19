"""Load the real G1, sensors and baseline as the creator user before handoff."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import traceback


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--kit-state", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Fresh physics probe receipt required")
    exit_code = 1
    try:
        from isaaclab.app import AppLauncher

        app = AppLauncher(
            headless=True,
            enable_cameras=False,
            device="cuda:0",
            kit_args="--portable-root " + str(args.kit_state),
        )
        import numpy as np
        import onnxruntime as ort

        sys.path.insert(0, str(args.input / "public"))
        from contract import DECIMATION
        from environment import StairPlant
        from policy import infer
        from suite import sample_cases

        case = sample_cases()[0]
        plant = StairPlant(case, diagnostics=True)
        observation = plant.reset(seeds=[case["seed"]])
        model = args.input / "baseline/policy.onnx"
        session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        state_dim = session.get_inputs()[1].shape[1]
        if type(state_dim) is not int or state_dim < 1:
            raise ValueError("Baseline needs an explicit memory width")
        # This is the declared policy-memory reset, not a missing measurement.
        state = np.zeros((1, state_dim), dtype=np.float32)
        control_steps = 10
        for _ in range(control_steps):
            packet = observation.detach().cpu().numpy()
            if packet.shape != (1, 475) or not np.isfinite(packet).all():
                raise ValueError("Invalid real simulation observation")
            targets, state = infer(session, packet, state)
            observation, _ = plant.step(targets)
        rays = plant.scene["height_scanner"].data.ray_hits_w.detach().cpu().numpy()
        if rays.shape != (1, 187, 3) or not np.isfinite(rays).all():
            raise ValueError("Invalid real height sensor")
        root = (plant.robot.data.root_pos_w - plant.origins)[0].detach().cpu().numpy()
        elapsed_sim_s = float(plant.elapsed.item())
        if (
            not np.isfinite(root).all()
            or not np.isfinite(elapsed_sim_s)
            or elapsed_sim_s <= 0
        ):
            raise ValueError("Physical stepping did not produce finite state")
        result = dict(
            status="ready",
            control_steps=control_steps,
            physics_steps=control_steps * DECIMATION,
            elapsed_sim_s=elapsed_sim_s,
            observation_shape=list(observation.shape),
            height_ray_shape=list(rays.shape),
            root_position_m=root.tolist(),
            baseline_policy_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),
        )
        args.output.write_text(json.dumps(result, indent=2) + "\n")
        exit_code = 0
    except Exception as exc:
        args.output.write_text(
            json.dumps(
                dict(status="error", error_type=type(exc).__name__, error=str(exc))
            )
            + "\n"
        )
        traceback.print_exc()
    finally:
        # Kit teardown can hang or mask an earlier Python exception with exit 0.
        # The parent owns the temporary Kit directory and removes it after exit.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(exit_code)


if __name__ == "__main__":
    main()
