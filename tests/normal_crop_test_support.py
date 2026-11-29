from pathlib import Path
from uuid import uuid4

from PIL import Image


def register_successful_normal_export(database, proposal_id: int, output_path: Path | None = None) -> Path:
    row = next(
        record for record in database.normal_crop_records()
        if int(record["id"]) == int(proposal_id)
    )
    if output_path is None:
        output_path = Path(row["path"]).parent / ".test-normal-exports" / (
            f"{int(proposal_id)}-{uuid4().hex}.webp"
        )
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), "teal").save(output_path, format="WEBP")
    processing = {
        "category": row["category"],
        "bbox_xyxy": row["bbox_xyxy"],
        "classification": {
            "main_tag": row.get("normal_main_tag"),
            "fullbody_state": row.get("normal_fullbody_state"),
            "subtags": row.get("normal_subtags") or [],
            "location": row.get("normal_location_value"),
            "taxonomy_version": row.get("normal_taxonomy_version"),
            "human_selected": True,
            "human_confirmed": True,
            "training_eligible": False,
        },
    }
    database.record_normal_crop_export(
        int(proposal_id),
        int(row["source_id"]),
        str(row["content_sha256"]),
        str(output_path),
        str(row["category"]),
        8,
        8,
        processing,
    )
    return output_path
