from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.yolo_model import YoloPreflightError, activate_yolo_checkpoint


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify and explicitly activate an exactly compatible staged YOLO checkpoint.")
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--labels", required=True, type=Path,
                        help="Authoritative one-class-name-per-line file in ID order.")
    parser.add_argument("--provenance", required=True,
                        help="Describe the checkpoint source/training run for the activation record.")
    arguments = parser.parse_args()

    checkpoint = arguments.checkpoint.resolve()
    labels = arguments.labels.resolve()
    print(f"Checkpoint: {checkpoint}")
    print(f"Authoritative labels: {labels}")
    print("The checkpoint's embedded labels and SHA256 will be verified before activation.")
    if input("Type ACTIVATE to explicitly select this checkpoint: ").strip() != "ACTIVATE":
        print("Activation cancelled; no model configuration changed.")
        return 1
    try:
        metadata = activate_yolo_checkpoint(
            checkpoint, labels, provenance=arguments.provenance, confirmed=True)
    except (OSError, YoloPreflightError, ValueError) as error:
        print(f"Activation rejected: {error}")
        return 1
    print(f"Activated checkpoint SHA256: {metadata['checkpoint_sha256']}")
    print("Active YOLO metadata: data/models/active_yolo.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
