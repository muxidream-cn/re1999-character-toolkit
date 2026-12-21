# re1999-character-toolkit

Character recognition and human review toolkit for *Reverse: 1999*: a local recognition API, a Vue 3 review workbench, SQLite data management, retraining/evaluation and a tag-driven model release pipeline.

[中文](README.md)

## What's inside

- **Recognition service**: CCIP features + head detection/cropping + a retrained kNN judge, exposed via FastAPI with per-head candidates and confidence scores.
- **Review workbench**: approve/correct roles head by head; move boxes, soft-delete, mark non-training data, defer or flag images. Approvals become the training set.
- **Scoring & test pages**: `/score` visualises vector similarity and candidate distribution; `/test` runs recognition on arbitrary images or folders.
- **Training & evaluation**: `scripts/train_release.py` one-click retraining writes reports, results and model vectors into `release/`, which the service loads directly; `scripts/build_index_all.py` rebuilds the unified retrieval index from SQLite.
- **Release pipeline**: the version in `package.json` drives tags; GitHub Actions publishes `manifest.json`, the inspection report `report.md` and training result files.

## Data & copyright notice

> **This dataset contains no original game artwork assets. It provides annotation information only; images must be obtained by users from legitimate channels.**

- In-game artwork (character art, CGs, wallpapers and head crops derived from them) is copyrighted by the rights holders of *Reverse: 1999*. It is for research only, is **not** licensed under this repository's MIT license, and is **not** distributed through this Git repository or any GitHub Release.
- The repository, releases and data directory contain **no original images or crops**. Users must obtain images from legitimate channels and place them under `data/images/` following the layout in [Data directory](#data-directory). Only the layout note [`data/images/README.md`](data/images/README.md) is tracked.
- This project provides **annotation information and model artifacts only**: SQLite schema/column comments (`src/db/`), label dictionaries, text reports from training/evaluation (`reports/`), and release manifests (`dist/manifest.json`).
- The `recognition.db` database is local runtime state (approvals, soft deletes, audit logs). It is **not tracked in Git** and not shipped with the repository; schema, DDL and comments live in code (`src/db/`), and an empty database can be created by `init_db()`.
- Upstream ONNX models (head detection, CCIP) are not redistributed in this repository. `dist/manifest.json` links to pinned HuggingFace commits; use `scripts/fetch_models.py` to download and verify SHA256.
- Recognition model files (`review_embeddings.f32`, `review_labels.json`) are not tracked either; their download URLs are listed in `dist/manifest.json`, and model metadata lives in its `model` field.

## Requirements

- Python 3.12 (3.12.x recommended; some wheels such as onnxruntime are not yet available for 3.13+)
- Node.js 20+ (to build the web UI)
- Windows / Linux / macOS; Windows one-click scripts are included

## Quick start

```bash
git clone https://github.com/muxidream-cn/re1999-character-toolkit.git
cd re1999-character-toolkit

# 1. Python environment
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 2. Download ONNX models into hf_cache (~195 MB, pinned commits + SHA256 check)
python scripts/fetch_models.py

# 3. Prepare image data: obtain images from legitimate channels and place them
#    under data/images/ following the layout below (no artwork ships with this
#    repository or its releases; the database is created automatically on first launch)

# 4. Build the web UI (output in web/dist, served by FastAPI)
cd web && npm install && npm run build && cd ..

# 5. Start (first model load takes ~6 s)
python scripts/run_api.py
# Workbench http://127.0.0.1:8000/   API docs http://127.0.0.1:8000/docs
```

On Windows you can double-click `start_review.bat` (wrapper for `start_review.ps1`): it checks/builds the web UI, starts the service and opens the browser. Options: `-Port`, `-LocalOnly`, `-ForceBuild`, `-SkipBuild`, `-NoBrowser`, `-Restart`.

For one-click retraining, double-click `start_train.bat` (equivalent to `python scripts/train_release.py`).

Data paths can be overridden with environment variables to keep images and the database on another disk:

| Variable | Meaning |
| --- | --- |
| `R1999_DATA_DIR` | Data directory, default `./data`; must contain `recognition.db` and `images/` |
| `R1999_DB` | Explicit database path (takes precedence over `R1999_DATA_DIR`) |
| `R1999_ARCHIVE_API_BASE` | Upstream role API base, default `http://127.0.0.1:1999` |
| `RE1999_ORT_THREADS` | ONNX Runtime inference threads, default 4 |
| `HF_ENDPOINT` | Model download mirror, default `https://hf-mirror.com` |

See [`.env.example`](.env.example) for more.

## Data directory

```text
data/
├─ recognition.db                  SQLite database (local runtime state, not in Git)
└─ images/                         Image assets (obtained by users, not in Git)
   ├─ art/official_art/...         Official character art (art)
   ├─ scene/vendor_cg/...          Third-party CGs (scene)
   ├─ scene/wallpaper_total/...    Full wallpaper set (scene)
   └─ crops/                       Approved head crops (referenced by head_crop.crop_path filename)
```

- `data/images/` is a placeholder directory: only `data/images/README.md` is tracked; image files are ignored. Obtain images from legitimate channels and place them in the categories above.
- `image.abs_path` stores paths relative to the data directory (`images/art/official_art/...`); `image.rel_path` is relative to `images/`; `head_crop.crop_path` stores a bare filename. The whole tree can be moved without breaking references.
- Migration helper: `scripts/relocate_dataset.py` copies the old layout into `data/images` and rewrites database paths (`--dry-run` supported).

## Scripts

| Script | Purpose |
| --- | --- |
| `scripts/run_api.py` | Start the recognition API + review workbench (FastAPI, port 8000) |
| `scripts/predict.py` | CLI recognition for one or more images |
| `scripts/refresh_candidates.py` | Recompute cached candidates for pending heads with the current model |
| `scripts/fetch_models.py` | Download ONNX models to `hf_cache` with SHA256 verification |
| `scripts/relocate_dataset.py` | Migrate old image layout into `data/images` and rewrite DB paths |
| `scripts/sync_upstream.py` | Sync roles from the upstream API into the SQLite `role` table |
| `scripts/train_release.py` | One-click retrain + package into `release/` (reports, results, vectors; loaded by the service) |
| `scripts/train_from_review.py` | Training core: retrain the kNN model on approved crops → `artifacts/review_model/` |
| `scripts/build_index_all.py` | Rebuild the unified retrieval index from SQLite → `artifacts/index_all/` |
| `scripts/evaluate.py` / `evaluate_by_category.py` | Retrieval evaluation (overall / by source category) |
| `scripts/export_training_set.py` | Export approved crops as a training set |
| `scripts/build_model_pack.py` | Build `dist/manifest.json`, sync `reports/` and stage `release/` assets |
| `scripts/prepare_release.py` | CI helper: validate version and collect release assets |
| `scripts/apply_schema_comments.py` | Write table/column comments into an existing SQLite DB |

## Pages & API

- `/` review workbench: approve head by head; confirmations write `head_crop` and `image_role`.
- `/score` scoring view: similarity of crops against training samples and role distribution.
- `/test` recognition test: upload an image or scan a local folder without writing to the DB.

Key endpoints:

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/health` | Service, model, index and database status |
| GET | `/api/roles` | Role list from SQLite `role` (`?q=` searches name/camp/race/tags) |
| POST | `/api/predict` | Recognize an uploaded or indexed image |
| GET | `/api/review/...` | Review queue, image details, submit/reset |
| GET | `/api/scoring/...` | Scoring data and thumbnails |
| POST | `/api/test/...` | Recognition test endpoints |

Full OpenAPI docs are available at `/docs` after startup.

## Training & evaluation

```bash
# One-click retrain + package: reports, results and model vectors all go to release/
# Restart the service afterwards to use release/review_embeddings.f32
python scripts/train_release.py

# Rebuild the unified index and evaluate
python scripts/build_index_all.py
python scripts/evaluate_by_category.py
```

The intermediate model directory is `artifacts/review_model/`, with crop embeddings cached in `artifacts/review_model/encode_cache.npz` (only new/changed crops are re-encoded), and the final/runtime model is `release/` (no `v1/v2/v3` suffixes); the version is tracked only in root `package.json`. Details: [`docs/training.md`](docs/training.md).

## Upstream decoupling

At runtime the service only reads local SQLite and never calls the 1999 port. To refresh role metadata while the upstream service is available:

```bash
python scripts/sync_upstream.py
python scripts/sync_upstream.py --dry-run
```

API contract: [`docs/upstream-api.md`](docs/upstream-api.md).

## Release process

1. Bump `version` in `package.json` and add a matching `## v<version>` section to `CHANGELOG.md`.
2. Locally run `python scripts/train_release.py` to produce `release/` and commit the updated `dist/manifest.json` and `reports/`.
3. Push tag `v<version>`. GitHub Actions verifies the tag against `package.json`, creates a Release and uploads `manifest.json`, `report.md`, `metrics.json`, `predictions.json`; release notes come from `CHANGELOG.md`.
4. Locally run `python scripts/build_model_pack.py --upload v<version>` to attach recognition model files (`review_embeddings.f32`, `review_labels.json`) to the Release; their URLs are already in the manifest.
5. ONNX URLs keep pointing to pinned HuggingFace commits and are not re-uploaded.

Client download: fetch `releases/latest/download/manifest.json` to get the newest published manifest, then download and verify `sha256` for each `files[].url`. Asset URLs are pinned to their manifest's version tag rather than `latest`, avoiding the brief 404 window before model binaries are manually attached to a new Release.

Manifest format, asset naming and troubleshooting: [`docs/release.md`](docs/release.md).

## Repository layout

```text
re1999-character-toolkit/
├─ src/                    # api / db / detect / encoders / retrieval / paths
├─ scripts/                # runtime, review, training, evaluation, sync and release scripts
├─ web/                    # Vue 3 + TypeScript + Vite frontend
├─ configs/                # default.yaml and other configs
├─ dist/                   # release manifest manifest.json (includes model metadata)
├─ reports/                # inspection report report.md, metrics.json, predictions.json
├─ docs/                   # data, training, release and upstream API docs
├─ data/                   # data directory (not in Git, images obtained by users)
├─ artifacts/              # local training/index outputs (not in Git)
├─ hf_cache/               # local model cache (not in Git)
├─ .github/workflows/      # release workflow
├─ CHANGELOG.md / LICENSE / README.md / README.en.md / requirements.txt / package.json
└─ start_review.bat / start_review.ps1 / start_train.bat
```

## License

- Code and documentation: [MIT License](LICENSE).
- Upstream ONNX models follow their original repository licenses (`deepghs/anime_head_detection`, `deepghs/ccip_onnx`).
- *Reverse: 1999* game artwork belongs to its rights holders and is **not** covered by the MIT license; it is for research only and not distributed in this repository or its releases.

## Known limitations

- Faceless / pure-scene images cannot be recognised reliably; scene images score lower than character art.
- In the legacy index, a multi-character image shared by several roles produces duplicate vectors, so candidates can tie; reviewers must confirm (the workbench shows a shared marker).
- The service has no authentication. Keep it on localhost or a trusted LAN; never expose it publicly.
- This project contains no original game artwork. The repository ships no images or crops; obtain images from legitimate channels and place them in the data directory before first use.
