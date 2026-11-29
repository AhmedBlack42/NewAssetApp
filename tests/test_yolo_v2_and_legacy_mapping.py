from __future__ import annotations

import unittest
import json
from pathlib import Path

from app.core.yolo_registry import (
    approved_yolo_classes,
    legacy_yolo_correction_targets,
    legacy_yolo_mapping,
)

ROOT = Path(__file__).resolve().parents[1]


class YoloV2AndLegacyMappingTests(unittest.TestCase):
    def test_v1_is_approved_and_v2_is_only_a_duplicate_draft(self):
        v1 = approved_yolo_classes()
        v2 = json.loads((ROOT / "TrainingDatasetStudio/registries/yolo_detector_v2.json")
                        .read_text(encoding="utf-8"))
        self.assertEqual(len(v1), 31)
        self.assertEqual(v1[17], "fullbody_swimsuit")
        self.assertEqual(v1[18], "fullbody_bikini")
        self.assertEqual(v2["classes"][31], {"id": 31, "name": "fullbody_bikini"})
        self.assertEqual(v2["classes"][:31],
                         [{"id": class_id, "name": v1[class_id]} for class_id in range(31)])

    def test_legacy_mapping_uses_v1_ids_and_explicit_human_choices(self):
        mapping = legacy_yolo_mapping()
        self.assertEqual(mapping["fullbody_swim"]["allowed_target_ids"], [17, 18])
        self.assertFalse(mapping["location_outdoor"]["automatic"])
        self.assertFalse(mapping["fullbody_swim"]["automatic"])
        self.assertEqual(legacy_yolo_correction_targets("location_outdoor"),
                         ((27, "location_park"), (28, "location_beach")))
        self.assertEqual(legacy_yolo_correction_targets("fullbody_swim"),
                         ((17, "fullbody_swimsuit"), (18, "fullbody_bikini")))
        self.assertEqual(mapping["fullbody_lingerie"]["target_name"], "fullbody_underwear")
        self.assertEqual(mapping["fullbody_casual"]["target_name"], "fullbody_clothed")
        self.assertEqual(mapping["fullbody_topless"]["mapping_type"], "state_metadata")
        self.assertEqual(mapping["fullbody_topless"]["state"], "topless")
        self.assertEqual(mapping["fullbody_bottomless"]["state"], "bottomless")
        self.assertFalse(mapping["action_event"]["automatic"])
        self.assertFalse(mapping["location_bed"]["automatic"])


if __name__ == "__main__":
    unittest.main()
