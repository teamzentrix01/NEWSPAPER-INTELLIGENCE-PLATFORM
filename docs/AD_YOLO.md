# YOLO Advertisement Detection

Two-stage advertisement detection integrated into the existing FastAPI extract → analyze pipeline.

## Approach

1. **Stage A — layout segmentation**  
   Model: `institutional/institutional-newspapers-segmenter-yolo26x` (`best.pt`)  
   Produces candidate region boxes on the rendered page image.

2. **Stage B — crop classification**  
   Model: `institutional/institutional-newspapers-crop-classifier-image-yolo26m-cls` (`best.pt`)  
   Keeps a region only when the top class is **Advertisement** and confidence ≥ `AD_YOLO_CLS_CONF`.

Crops are taken from the **original rendered page** (not the model input tensor). Bounding boxes are clipped to page bounds and converted to the platform’s PDF-point page coordinates before `save_finding` stores the ad + PNG crop via existing `storage.put`.

When `AD_YOLO_ENABLED` is off or models fail to load, the platform keeps the previous heuristic `ad_candidates` path. Failures are recorded on job metrics (`yolo_error`) and never reported as successful YOLO detections.

## License and attribution (read before commercial use)

| Asset | License / terms |
|-------|-----------------|
| Institutional Newspapers **pipeline source** | AGPL-3.0 — **not copied** into this project |
| Segmenter + crop-classifier **weights** | Custom Institutional Data Initiative Terms of Use: **noncommercial use only**, **no redistribution**, attribution required, gated download |

Attribution (required for public-facing use of the models):

> Institutional Newspapers provided by the Institutional Data Initiative with source material contributed by Boston Public Library, available at https://institutional.org.

**Decision required:** If this product is commercial (or affiliated with a commercial organization), contact `contact@institutional.org` before downloading or using the weights, or use only the heuristic detector (`AD_YOLO_ENABLED=0`).

## Setup

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pip install -r requirements-yolo.txt
# Accept model terms on Hugging Face, then either:
#  - set HF_TOKEN and let snapshot_download cache under AD_YOLO_CACHE_DIR, or
#  - place best.pt under AD_YOLO_SEGMENTER_PATH / AD_YOLO_CLASSIFIER_PATH
```

Set in `.env`:

```
AD_YOLO_ENABLED=1
AD_YOLO_DEVICE=cpu
AD_YOLO_HALF=0
```

Check readiness:

```
GET /api/ad-detection/status
```

## Triggering detection

Unchanged product flow:

1. Upload PDF **or** JPG/PNG/TIFF via `POST /api/newspapers/upload` (images are wrapped as a one-page PDF).
2. Local worker runs `extract_page` → `analyze_page`.
3. With YOLO enabled, `analyze_page` calls `ad_yolo.detect_advertisements` and persists ads through existing `save_finding` (crop asset, OCR, enrichment).
4. Re-run with `POST /api/newspapers/{id}/reprocess` (creates a fresh edition; avoids uncontrolled duplicates on the same paper row).

## CPU notes

- Device is auto-detected (`cuda` only when `torch.cuda.is_available()`).
- Half precision is **disabled on CPU**.
- Expect multi-second to multi-minute pages on CPU depending on `AD_YOLO_IMGSZ` and page size; lower `AD_YOLO_IMGSZ` (e.g. 640) for speed at some recall cost.

## Manual smoke test with real weights

```powershell
$env:AD_YOLO_ENABLED="1"
$env:AD_YOLO_SEGMENTER_PATH=".\data\yolo_models\segmenter"
$env:AD_YOLO_CLASSIFIER_PATH=".\data\yolo_models\classifier"
.\.venv\Scripts\python.exe -c "from PIL import Image; from app import ad_yolo; print(ad_yolo.detect_advertisements(Image.open('sample_page.png'), {'width':1000,'height':1400}))"
```

Unit tests mock Ultralytics and do not download weights.
