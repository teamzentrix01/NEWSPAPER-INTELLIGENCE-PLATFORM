"""Manual smoke test for real YOLO weights (not run in CI).

Usage:
  set AD_YOLO_ENABLED=1
  set AD_YOLO_SEGMENTER_PATH=...\\segmenter   # folder with best.pt
  set AD_YOLO_CLASSIFIER_PATH=...\\classifier
  python -m tools.smoke_ad_yolo path\\to\\page.png
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: python -m tools.smoke_ad_yolo <page.png|jpg>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 2

    from app import ad_yolo

    if not ad_yolo.is_enabled():
        print("Set AD_YOLO_ENABLED=1", file=sys.stderr)
        return 2

    status = ad_yolo.model_status()
    print(json.dumps({"status": status}, indent=2))
    if not status.get("loaded"):
        return 1

    image = Image.open(path)
    page = {"width": image.width, "height": image.height}
    ads = ad_yolo.detect_advertisements(image, page)
    print(json.dumps({"count": len(ads), "detections": ads}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
