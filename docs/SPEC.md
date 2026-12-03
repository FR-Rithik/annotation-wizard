Annotation Wizard: Technical Documentation
Version 1.1 (draft) · December 2026 · Author: Md. Fazle Rabbi Rithik
Status: design proposal, ready for implementation planning. Items marked Decided come from the author. Items marked Proposed are recommended defaults that can be changed without breaking the rest of the design.
1. Introduction
1.1 Purpose
Annotation Wizard is a web platform that turns a trained model into a dataset annotation assistant. A user uploads a dataset, chooses a model, the platform runs the model to produce predictions, and the user reviews and corrects those predictions before exporting a clean, labelled dataset.
This document specifies what to build: requirements, architecture, data model, the model adapter contract, the processing pipeline, the API, security, deployment, testing, and a phased roadmap. Diagrams (system, entity-relationship, state, activity, and sequence) are included in the relevant sections.
1.2 Background
The project generalizes an existing road-damage annotation application that is tied to a single detection model. The goal is to replace the hard-wired model with a registry of models behind one common pipeline, so the same upload, review, and export workflow works for different data types.
1.3 Goals and non-goals
Goals
Let an admin register models and versions, and let users run them on their own datasets.
Provide one standardized pipeline: upload, input processing, execution, output processing, export.
Support two lightweight model types in version 1: image object detection and text classification.
Make review fast: filter by confidence, correct predictions, and reset to the original prediction.
Keep every run reproducible by pinning the model version and parameters.
Keep a clear record of who did what (run timeline and audit log).
Non-goals for version 1
Automatic integration of arbitrary uploaded models or arbitrary uploaded code.
Model training, fine-tuning, or evaluation dashboards.
Video, audio, segmentation masks, multi-label text, or text span annotation.
Real-time collaboration, organizations, teams, or billing.
Full edit history of every annotation change (only original and final versions are kept).
Native mobile apps.
1.4 Scope of version 1
Area
Image task
Text task
Task type
Object detection (bounding boxes)
Single-label classification (one label per row)
Dataset upload
ZIP of JPEG, PNG, or WebP images
CSV file with a header row
Item
One image
One CSV row (text column chosen by the user)
Model artifact
ONNX (for example a YOLO export)
ONNX (string-input pipeline, or transformer plus tokenizer file)
Review UI
Canvas with editable boxes and class
Table with predicted label, confidence, accept or change
Export formats
YOLO, COCO, canonical JSON
CSV, canonical JSON
1.5 Design principles
Model-extensible, not model-magical. A new model type needs an adapter that follows a defined contract. Uploading a file never integrates a model by itself.
Thin core, thick adapters. The core knows about datasets, runs, items, and annotations. Everything specific to a model lives in its adapter.
Keep the original, keep the final. Model output is stored once and never changed. The user’s corrections live beside it.
Reproducible runs. A run records the exact model version, configuration, and parameters it used.
Fail per item, not per run. One corrupt image must not destroy a run of 500.
Boring technology. Prefer a small number of well-known components over clever infrastructure.
1.6 Glossary
Term
Meaning
Model
A named capability, for example “Road damage detector”. Has a task type and an adapter key.
Model version
A specific artifact plus label map and configuration. Immutable once a run has used it.
Adapter
Python code in the repository that implements the pipeline contract for one task type or model family.
Task type
The kind of output a model produces: image_detection or text_classification.
Dataset
A user’s uploaded collection of items of one data type.
Item
One unit inside a dataset: an image or a text row.
Run
One execution of a model version over a dataset. Also called a job.
Run item
The processing and review state of one item inside one run.
Annotation
A box or label attached to a run item.
Original
The annotation exactly as produced by the model. Never modified.
Current
The annotation after user edits. This is the final version used for export.
Label map
Mapping from class index to label name for a model version.
Export
A generated, downloadable snapshot of final annotations in a chosen format.
Run event
A user-visible entry in a run’s timeline.
Audit event
A security and accountability record, visible to admins only.
1.7 Decision log
ID
Decision
Status
D1
Start with two lightweight model types: image and text
Decided
D2
Keep only the original and final version of each annotation
Decided
D3
Adapters are code in the repository. Admins register models and tune exposed parameters. No arbitrary code upload.
Proposed
D4
ONNX is the only supported artifact format in version 1
Proposed
D5
Runs execute in a background worker from day one, using a PostgreSQL-backed queue
Proposed
D6
Files are stored on local disk behind a storage interface (S3-compatible later)
Proposed
D7
Image task is object detection. Text task is single-label classification.
Proposed
D8
Email and password authentication, JWT in an httpOnly cookie, Argon2id hashing
Proposed
D9
One reviewer per run (the run owner) in version 1
Proposed
D10
Datasets and exports expire after 30 days unless extended
Proposed
2. Requirements
2.1 Actors and roles
Actor
Description
Key capabilities
Guest
Unauthenticated visitor
View landing page, register, log in
Demo user
Limited account for evaluation
Use active models on very small datasets, own data purged after 24 hours
User
Registered account
Manage own datasets, runs, reviews, and exports
Admin
Operator of the platform
Everything a user can do, plus manage users and models, view all runs and the audit log
System
Worker and scheduler processes
Execute runs, build exports, expire data, recover stalled work
use case diagram · 3 actors, 10 use cases
Guests can only register and sign in. Users, including demo users with quotas, work on their own data. Admins add model and user management and read-only visibility across users.
2.2 Functional requirements
Priority: M = must for version 1, S = should, ideally in version 1.
Accounts and access (AUTH)
ID
Requirement
Pri
AUTH-01
A guest can register with email and password.
M
AUTH-02
A user can log in and log out. Sessions use a short-lived JWT in an httpOnly, secure cookie.
M
AUTH-03
Access is controlled by role: admin, user, demo.
M
AUTH-04
An admin can create users, deactivate users, and change roles.
M
AUTH-05
A user can reset a forgotten password by email.
S
AUTH-06
Demo accounts have enforced limits (items per dataset, one active run, automatic data purge).
S
Model registry (MOD)
ID
Requirement
Pri
MOD-01
An admin can register a model with name, description, task type, and adapter key.
M
MOD-02
An admin can add a model version by uploading an ONNX artifact with a label map and configuration. The platform records a SHA-256 checksum.
M
MOD-03
Version configuration is validated against the schema published by the adapter.
M
MOD-04
Activating a version runs a smoke test through the adapter on a built-in sample.
S
MOD-05
Only active versions can be selected for new runs. A version used by any run cannot have its artifact, label map, or configuration changed.
M
MOD-06
Users can list active models with description, task type, expected input, and labels.
M
MOD-07
An admin can retire a version without affecting existing runs or exports.
M
Datasets and upload (DAT)
ID
Requirement
Pri
DAT-01
A user can upload a dataset: a ZIP of images or a CSV file.
M
DAT-02
Uploads are validated for type, size, item count, and structure, producing a validation report.
M
DAT-03
Items and their metadata are stored. Image thumbnails are generated.
S
DAT-04
A user can list, inspect, and delete their own datasets.
M
DAT-05
For CSV uploads, the user selects which column contains the text.
M
DAT-06
Datasets expire according to the retention policy and can be extended by the owner.
S
Runs and pipeline (JOB)
ID
Requirement
Pri
JOB-01
A user can create a run by choosing a dataset, an active model version, and optional parameters.
M
JOB-02
The platform rejects a run when dataset data type and model task type are incompatible.
M
JOB-03
Runs are queued and executed asynchronously by a worker.
M
JOB-04
The UI shows run status and progress (items done of total).
M
JOB-05
A failing item is recorded and skipped. The run ends as completed_with_errors if some items failed.
M
JOB-06
A user can cancel a queued or running run.
S
JOB-07
A user can retry the failed items of a run.
S
JOB-08
A user can start a new run on the same dataset with a different model version or parameters.
M
JOB-09
Every run has a timeline of events visible to its owner.
M
Review (REV)
ID
Requirement
Pri
REV-01
The review screen shows predictions per item, with access to the original value.
M
REV-02
Image: the user can add, move, resize, and delete boxes and change a box class.
M
REV-03
Text: the user can accept or change the predicted label.
M
REV-04
The user can filter by confidence threshold, class or label, and item review status.
M
REV-05
Edits autosave to the current value. The original value is never modified.
M
REV-06
The user can mark an item reviewed and mark the whole run reviewed.
M
REV-07
The user can bulk-accept all items above a chosen confidence.
S
REV-08
The review screen supports keyboard shortcuts.
S
REV-09
The user can reset one annotation, or one whole item, to the original prediction.
M
Export (EXP)
ID
Requirement
Pri
EXP-01
A user can export final annotations: image as YOLO, COCO, or JSON; text as CSV or JSON.
M
EXP-02
The export scope is either all items or reviewed items only.
M
EXP-03
Exports are built in the background as an immutable snapshot with a checksum.
M
EXP-04
For image exports the user can choose to include the image files.
S
EXP-05
Export files expire after a configurable period.
S
History and audit (AUD)
ID
Requirement
Pri
AUD-01
The platform records audit events for authentication, user and model administration, data lifecycle, runs, and exports.
M
AUD-02
The audit log is append-only and visible to admins only, with filters by actor, action, entity, and date.
M
AUD-03
A user can see the timeline of their own runs.
M
AUD-04
Review activity is recorded as summarized events, for example “review saved, 12 edits”.
M
Administration (ADM)
ID
Requirement
Pri
ADM-01
An admin dashboard shows users, models, recent runs, and storage use.
S
ADM-02
An admin can view any run but cannot edit another user’s annotations.
M
2.3 Non-functional requirements
Category
Requirement
Performance
A 500-image, 100 MB ZIP is validated and ingested in about 30 seconds. A light CPU model processes an image in about 1 second or less. A review page of 50 items loads in under 1 second. Non-heavy API calls have a 95th percentile under 300 ms.
Scale
Single node. About 5 concurrent users and 2 concurrent runs (configurable).
Reliability
No data loss on worker crash. Stalled runs are detected and resumed. Uploads are atomic: a dataset is either ready or clearly invalid.
Security
See section 10. Defence in depth for uploads, artifacts, and access control.
Usability
Latest Chrome, Firefox, and Edge on desktop. Review is fully usable by keyboard. Tablet layout on a best-effort basis.
Accessibility
Label colours meet WCAG AA contrast and are never the only way to tell classes apart.
Maintainability
Typed code, linting, versioned database migrations, and automated tests for core services.
Portability
Runs with Docker Compose on one machine. No cloud services required.
Observability
Structured JSON logs with request IDs, health and readiness endpoints, basic run metrics.
Data retention
Configurable expiry for datasets, exports, and demo data. Users can delete their own data.
2.4 Assumptions and constraints
One server runs the whole system. Inference runs on CPU with ONNX Runtime.
Models are supplied as ONNX files whose pre-processing and post-processing are known to the adapter.
Upload limits (proposed defaults): 100 MB per upload, 500 images per dataset, 10 MB per image, 5,000 rows per CSV, 5,000 characters per text cell. All limits are configuration values.
All timestamps are stored in UTC. The interface is in English.
Text classification is single-label. Multi-label support is a later extension.
3. System architecture
3.1 Overview
The system is a modular monolith with two runtime processes sharing one codebase: an API server and a background worker. A browser single-page application talks to the API over HTTPS. The API stores metadata in PostgreSQL and files on disk through a storage interface. Long-running work (input validation, model runs, export building) is represented as rows in the database and executed by the worker.
3.2 System diagram
The diagram below shows the main components and the direction of calls.
system architecture · 7 components
The API and the worker never call each other directly. They coordinate through rows in PostgreSQL and files on the shared volume, and both import the same adapter code.
3.3 Components and responsibilities
Component
Responsibility
Web app (SPA)
Authentication screens, dataset upload, run creation and progress, review screens (box editor and label table), exports, admin screens.
API server
Request validation, authentication and authorization, REST endpoints, run and export creation, serving files with access checks.
Worker
Claims queued work, runs the five pipeline stages through adapters, updates progress, writes events, builds exports, recovers stalled work.
Adapter registry
Maps an adapter key to a Python adapter class and its configuration schema.
Adapters
Model-specific validation, pre-processing, inference, post-processing, and export mapping.
Storage service
Reads and writes dataset files, model artifacts, and export files behind one interface.
PostgreSQL
System of record for metadata, annotations, queue state, events, and audit log.
Scheduler
Periodic tasks inside the worker: expire data, expire exports, requeue stalled runs, purge demo data.
3.4 Technology stack (proposed)
Layer
Choice
Reason
Backend API
Python 3.11+, FastAPI, Pydantic v2
Typed, quick to build, matches ML tooling.
ORM and migrations
SQLAlchemy 2, Alembic
Mature, explicit migrations.
Database
PostgreSQL 16
JSONB for annotations and configuration, strong constraints, SKIP LOCKED for queueing.
Worker
Same codebase, separate process, PostgreSQL-backed queue
No extra broker for version 1. Replaceable by Redis later.
Inference
ONNX Runtime (CPU), NumPy, Pillow
Light and portable.
Auth
Argon2id password hashing, JWT in httpOnly cookie
No third-party dependency.
Frontend
React with TypeScript, Vite, a canvas library for the box editor
Good fit for an interactive editor.
Storage
Local disk volume behind a StorageBackend interface
Simple now, S3 or MinIO later.
Packaging
Docker and Docker Compose
One-command local and server setup.
CI
GitHub Actions: lint, type-check, tests, build images
Fast feedback.
3.5 Deployment view
A single Docker Compose project with four services: web (static files served by a reverse proxy), api, worker, and db. The api and worker containers share a read-write volume for datasets, model artifacts, and exports. The reverse proxy terminates TLS and enforces request size limits for uploads.
3.6 Key architectural decisions
Modular monolith. One codebase, clear module boundaries (auth, models, datasets, runs, review, exports, audit). Easier to build and debug than microservices at this scale.
Database as queue. The runs and exports tables carry their own state. A worker claims a row with FOR UPDATE SKIP LOCKED. This keeps queue state and business state consistent in one transaction.
Adapter registry in code. Adding a model type means adding a class, not uploading code at runtime. This keeps the security model simple.
Storage behind an interface. No part of the application builds file paths by hand.
4. Data design
4.1 Conceptual overview
A dataset holds items. A run applies one model version to one dataset and creates one run item per dataset item. Each run item holds annotations, and every annotation stores the model output (original) beside the user-corrected value (current). An export is an immutable snapshot of one run. Run events give each run a timeline, and the audit log records security-relevant actions across the system.
4.2 ER diagram
The diagram shows the ten core entities with their keys and main columns. Full column lists follow in section 4.3.
entity-relationship diagram · 10 entities
The annotations table is the heart of the review workflow: each row carries the original model output and the current user-corrected value. The audit log is not drawn because it has no foreign keys by design.
4.3 Table specifications
All primary keys are UUIDs unless stated. All timestamps are timestamptz in UTC.
users
Column
Type
Notes
id
uuid
Primary key
email
text
Unique, stored lowercase
password_hash
text
Argon2id
display_name
text
role
enum
admin, user, demo
is_active
boolean
Deactivated users cannot log in
created_at, last_login_at
timestamptz
models
Column
Type
Notes
id
uuid
Primary key
slug
text
Unique, URL-safe
name, description
text
Shown to users
task_type
enum
image_detection, text_classification
adapter_key
text
Must exist in the adapter registry
is_active
boolean
Inactive models are hidden from new runs
created_by
uuid
FK to users
created_at
timestamptz
model_versions
Column
Type
Notes
id
uuid
Primary key
model_id
uuid
FK to models
version
text
Unique together with model_id
artifact_path
text
Storage key of the ONNX file
artifact_sha256
text
Integrity check, recorded at upload
label_map
jsonb
Class index to label name, for example {"0": "D00", "1": "D10"}
config
jsonb
Validated against the adapter’s JSON Schema
status
enum
draft, active, retired
created_by, created_at, activated_at
Audit fields
datasets
Column
Type
Notes
id
uuid
Primary key
owner_id
uuid
FK to users
name
text
data_type
enum
image, text
status
enum
uploading, validating, ready, invalid, deleted
source_filename
text
Original upload name
item_count, size_bytes
integer, bigint
Filled after ingestion
text_column
text
Text datasets only
validation_report
jsonb
Accepted, rejected, and warnings per file or row
created_at, expires_at
timestamptz
Retention
dataset_items
Column
Type
Notes
id
uuid
Primary key
dataset_id
uuid
FK to datasets, cascade on delete
ordinal
integer
Stable order, unique within the dataset
storage_key
text
Image items: file location
text_content
text
Text items: the text to classify
metadata
jsonb
Image width and height, original file name, CSV row index and other columns
sha256
text
Content hash
runs
Column
Type
Notes
id
uuid
Primary key
owner_id, dataset_id, model_version_id
uuid
Foreign keys
status
enum
queued, running, completed, completed_with_errors, failed, cancelled
review_status
enum
not_started, in_progress, reviewed
params
jsonb
Run-time overrides, for example confidence threshold
items_total, items_done, items_failed
integer
Progress counters
error_summary
text
Run-level failure reason
claimed_by, heartbeat_at
text, timestamptz
Worker ownership and stall detection
created_at, queued_at, started_at, finished_at
timestamptz
Timeline
run_items
Column
Type
Notes
id
uuid
Primary key
run_id, dataset_item_id
uuid
Foreign keys, unique together
status
enum
pending, processing, succeeded, failed
error_message
text
Set when processing failed
inference_ms
integer
For metrics
review_status
enum
pending, reviewed
reviewed_by, reviewed_at
uuid, timestamptz
annotations
Column
Type
Notes
id
uuid
Primary key
run_item_id
uuid
FK to run_items, cascade on delete
kind
enum
bbox, label
original
jsonb
Model output. Never updated. Null when the user added the annotation.
current
jsonb
Final value. Null when the annotation is deleted.
status
enum
unchanged, edited, added, deleted
confidence
numeric
Copied from the original for fast filtering
schema_version
smallint
Version of the JSON shape
updated_by, updated_at
uuid, timestamptz
Last editor
exports
Column
Type
Notes
id
uuid
Primary key
run_id, requested_by
uuid
Foreign keys
format
enum
yolo, coco, json, csv
scope
enum
all, reviewed_only
include_files
boolean
Image exports only
status
enum
queued, running, ready, failed, expired
file_path, file_sha256, size_bytes, item_count
Result of a successful build
error_message
text
created_at, expires_at
timestamptz
run_events (user-visible timeline)
Column
Type
Notes
id
bigserial
Primary key, gives ordering
run_id
uuid
FK to runs, cascade on delete
event_type
text
For example queued, started, item_failed, completed, review_saved, export_requested
message
text
Human-readable line
payload
jsonb
Small structured details
created_at
timestamptz
audit_logs (admin-only, append-only)
Column
Type
Notes
id
bigserial
Primary key
occurred_at
timestamptz
actor_id
uuid
Nullable, no foreign key
actor_role
text
Role at the time of the action
action
text
For example auth.login, model.activate, dataset.delete
entity_type, entity_id
text
What was acted on, no foreign key
outcome
enum
success, denied, error
ip_address, user_agent
inet, text
details
jsonb
Small structured context, never secrets or file content
4.4 Constraints and indexes
Unique: (model_id, version), (dataset_id, ordinal), (run_id, dataset_item_id), users.email, models.slug.
At most one active label per run item: a partial unique index on annotations(run_item_id) where kind = 'label' and status <> 'deleted'.
Annotation state checks: status = 'added' requires original IS NULL. status = 'deleted' requires current IS NULL. unchanged and edited require original IS NOT NULL. The service layer also enforces that unchanged means current equals original.
Model version immutability: updates to artifact_path, artifact_sha256, label_map, and config are rejected once any run references the version.
Queue index: runs(status, queued_at) for claiming work. Other indexes: runs(owner_id, created_at desc), run_items(run_id, status), annotations(run_item_id), exports(status, expires_at).
Audit indexes: audit_logs(occurred_at), (actor_id, occurred_at), (entity_type, entity_id).
The application database role has only INSERT and SELECT on audit_logs, which makes the log append-only in practice.
Deleting a dataset marks it deleted, then a purge task removes files and cascades to items, runs, run items, annotations, exports, and run events. Audit records remain.
4.5 Annotation JSON shapes
The same shape is used in original and current. Coordinates are pixels of the original image, origin at the top-left, in x_min, y_min, x_max, y_max order. The adapter removes any resizing or padding before storing. The label name is stored next to the label id so exports stay correct even if a label map changes in a later version.
Bounding box (kind = bbox):
{  "label_id": 2,  "label": "D20",  "box": { "x_min": 112.4, "y_min": 240.0, "x_max": 388.9, "y_max": 401.3 },  "score": 0.83}
Text label (kind = label):
{  "label_id": 1,  "label": "positive",  "score": 0.91,  "scores": { "negative": 0.07, "positive": 0.91, "neutral": 0.02 }}
When a user changes a value, current holds the new shape without score and scores, because a score only describes model output.
4.6 Storage layout
/data  datasets/{dataset_id}/source/upload.{zip|csv}     original upload, kept until purge  datasets/{dataset_id}/items/{ordinal}.{ext}       image items only  datasets/{dataset_id}/thumbs/{ordinal}.webp       image thumbnails  models/{model_id}/{version}/model.onnx  models/{model_id}/{version}/tokenizer.json        text models, when needed  exports/{export_id}.zip
The database stores storage keys relative to /data. Only the storage service turns a key into a path.
5. Model adapter contract
5.1 Responsibilities
The core never contains model-specific logic. An adapter never touches the database or the web layer.
Owned by the core
Owned by the adapter
Authentication, ownership, access checks
Validating an upload for its data type
Persisting datasets, items, runs, annotations
Turning an upload into items
Queueing, progress, retries, cancellation
Pre-processing an item for the model
Run events and the audit log
Running inference
Review API and autosave
Converting raw output into canonical annotations
Export packaging, checksums, expiry
Writing each export format
The registry of adapters by key
Publishing its configuration schema and UI hints
5.2 Interface
Each adapter is a Python class registered under an adapter_key. The worker calls its methods in the order of the pipeline stages (section 6.1).
from typing import Any, Iterable, Protocolclass Adapter(Protocol):    adapter_key: str                     # e.g. "yolo_detection"    task_type: str                       # "image_detection" | "text_classification"    data_type: str                       # "image" | "text"    annotation_kind: str                 # "bbox" | "label"    export_formats: tuple[str, ...]      # e.g. ("yolo", "coco", "json")    # Admin side: registering a model version    def config_schema(self) -> dict: ...    def validate_artifact(self, path: str, label_map: dict, config: dict) -> None: ...    def smoke_test(self, session: "ModelSession") -> None: ...    # Stages 1 and 2: upload and input processing    def validate_upload(self, upload: "UploadFile", options: dict) -> "ValidationReport": ...    def ingest(self, upload: "UploadFile", options: dict) -> Iterable["NewItem"]: ...    # Stages 3 and 4: execution and output processing    def load(self, artifact_path: str, label_map: dict, config: dict) -> "ModelSession": ...    def preprocess(self, item: "Item", session: "ModelSession") -> Any: ...    def infer(self, batch: Any, session: "ModelSession") -> Any: ...    def postprocess(self, raw: Any, item: "Item", session: "ModelSession",                    params: dict) -> list["Annotation"]: ...    # Stage 5: export    def export(self, fmt: str, run: "Run", items: Iterable["ItemWithAnnotations"],               out_dir: str) -> "ExportResult": ...
Rules every adapter follows:
No database access and no network access. An adapter reads only the paths it is given.
A problem with one item raises ItemError. The core records it on the run item and continues.
A problem that makes the whole run meaningless, such as a corrupt artifact or a label map that does not match the model output, raises AdapterError. The core fails the run.
postprocess returns canonical annotations (section 4.5), always in original coordinates.
config_schema returns JSON Schema. The admin form and the server-side validation are both generated from it.
adapter class diagram · 6 classes
The worker and the API reach adapters only through the registry, which resolves an adapter by the key stored on the model.
5.3 Image detection adapter
Adapter key yolo_detection. Handles YOLO-style ONNX detectors. The road-damage detector is the first model registered with it, with a label map such as D00, D10, D20, and D40.
Aspect
Specification
Upload
ZIP containing JPEG, PNG, or WebP files. Nested archives are rejected. File names are flattened and sanitized.
Validation
Each file is decoded with Pillow, not trusted by extension. Limits: 500 images, 10 MB per file, 40 megapixels per image. Invalid files are listed in the validation report.
Config fields
input_size (default 640 by 640), conf_threshold (0.25), iou_threshold (0.45), max_detections (300), pad_value (114), output_layout (describes the tensor shape the model emits)
Pre-processing
Apply EXIF orientation, convert to RGB, resize with preserved aspect ratio and pad to input_size (letterbox), scale to 0–1, arrange as a float32 CHW tensor.
Post-processing
Decode the output tensor, drop boxes below conf_threshold, apply class-wise non-maximum suppression, undo the letterbox to original pixels, clip to image bounds, attach label names from the label map.
Run parameters
conf_threshold and iou_threshold can be overridden per run.
Export formats
YOLO: one .txt per image with class cx cy w h normalized to 0–1, plus data.yaml and optionally the images. COCO: instances.json with images, annotations (bbox as [x, y, width, height] in pixels), and categories. JSON: the canonical shape.
5.4 Text classification adapter
Adapter key onnx_text_classifier. Handles single-label classifiers exported to ONNX.
Aspect
Specification
Upload
CSV, UTF-8, with a header row. Delimiter is detected (comma, semicolon, tab). The user picks the text column after the file is parsed.
Validation
Limits: 5,000 rows, 5,000 characters per cell. Empty text cells are skipped and counted in the validation report. Other columns are kept in item metadata for export.
Artifact
Either one ONNX file that accepts strings (for example an exported TF-IDF pipeline) or an ONNX file plus tokenizer.json for transformer models.
Config fields
max_length (default 256 tokens), input_names, low_confidence_threshold (default 0.6, used to highlight rows in review), top_k (1 in version 1)
Pre-processing
Normalize whitespace, truncate to max_length, tokenize when a tokenizer file exists.
Post-processing
Apply softmax, pick the highest-scoring class, and produce exactly one label annotation per item. All class scores are stored in original.scores.
Export formats
CSV: the original columns plus predicted_label, final_label, confidence, review_status, and changed. JSON: the canonical shape.
5.5 Registering a model version
The admin creates a model: name, description, task type, and adapter key.
The admin adds a version: uploads the ONNX file (and tokenizer if needed), enters the label map, and fills the configuration form generated from the adapter’s schema.
The platform stores the file, computes SHA-256, and calls validate_artifact. Errors are shown to the admin and nothing is activated.
The admin activates the version. The platform runs smoke_test on a built-in sample. Activation fails if the smoke test fails.
The version appears in the user’s model list. From this point its artifact, label map, and configuration are locked once a run uses it. To change them, the admin creates a new version.
5.6 Adding a new adapter (developer checklist)
Implement the Adapter interface in a new module and register it under a unique key.
Publish a JSON Schema for its configuration, with sensible defaults.
Reuse an existing annotation kind if possible. A new kind also needs a review component, an export mapping, and a JSON shape in section 4.5.
Write unit tests with a tiny fixture dataset and a tiny model, covering a valid item, a corrupt item, and an empty dataset.
Add the adapter to the documentation: upload rules, config fields, and export formats.
6. Processing pipeline and runs
6.1 The five pipeline stages
Every model type goes through the same five stages. The core owns the sequence and the bookkeeping. The adapter supplies the model-specific work inside each stage.
#
Stage
Runs in
Input
Output
On failure
1
Upload
API
File from the user
Stored upload, dataset row in validating
Over-limit uploads are rejected with a clear error.
2
Input processing
Worker
Stored upload
Validated items, thumbnails, validation report
Invalid files or rows are listed. The dataset is ready if at least one item is valid, otherwise invalid.
3
Execution
Worker
Items and a loaded model session
Raw model output per item
The item fails and is recorded. The run continues.
4
Output processing
Worker
Raw output
Canonical annotations, stored with original equal to current and status unchanged
The item fails and is recorded.
5
Export
Worker
Final annotations
Export file with checksum
The export is marked failed with a message.
The worker picks up datasets in validating and exports in queued the same way it picks up runs, so no stage blocks an API request.
6.2 Run state machine
A run has a processing status and, separately, a review status. The processing status moves as follows.
run state machine · 6 states
A run ends as completed when every item succeeded, as completed_with_errors when some items failed, as failed when an adapter error occurs or no item succeeded, and as cancelled when the user stops it. Only completed_with_errors can be retried. For a failed run, the user starts a new run.
6.3 End-to-end activity
The diagram follows one dataset from upload to download and shows who does what.
end-to-end activity diagram · 3 swimlanes
A failed validation sends the user back to the upload step with a report. Everything after a valid upload is driven by the user’s choices, with the worker handling the slow steps.
6.4 Run execution sequence
run execution sequence · 5 participants
The API only writes the run and its items, then returns. The worker claims the run, loops over items, and writes results. The browser reads progress from the API and never holds a connection open for inference.
6.5 Worker design
Claiming work. A worker claims one queued run atomically, so two workers never take the same run:
UPDATE runs   SET status = 'running', claimed_by = :worker_id, started_at = now(), heartbeat_at = now() WHERE id = (SELECT id FROM runs              WHERE status = 'queued'              ORDER BY queued_at              FOR UPDATE SKIP LOCKED              LIMIT 1)RETURNING *;
Concurrency. Each worker processes a configurable number of runs at once (default 2). Items within a run are processed one after another. The ONNX session for a model version is created once per run and reused for every item.
One unit of work per item. For each item the worker writes the annotations and the run item status in one transaction. A crash therefore never leaves an item half done.
Progress. Counters on the run are updated every few items rather than every item, to avoid a write on each iteration. A run event is added at coarse milestones such as every 10 percent.
Heartbeat and recovery. A running run updates heartbeat_at periodically. The scheduler requeues any running run whose heartbeat is older than a configured limit. On resume the worker skips run items that are already succeeded or failed, so recovery repeats no work.
Failure policy.
Situation
Result
One item raises ItemError or exceeds its timeout
Run item failed with a message. The run continues.
Failure rate passes a threshold after a minimum number of items (configurable)
The run stops early and ends as failed.
AdapterError, for example a corrupt artifact
The run ends as failed.
All items processed, at least one failed and at least one succeeded
completed_with_errors
All items processed and none failed
completed
Cancellation. Cancelling a queued run takes effect at once. For a running run the API sets the status to cancelled, and the worker checks it between items and stops. Results already produced are kept.
Retry failed items. The run returns to queued with its failed run items reset to pending. Succeeded items are not touched. A run event records the retry.
Graceful shutdown. On a stop signal the worker finishes the current item, returns its run to queued, and exits.
Run events. The timeline shown to users uses these event types: queued, started, progress, item_failed, completed, completed_with_errors, failed, cancelled, retried, review_started, review_saved, reviewed, export_requested, export_ready.
7. Annotation review
7.1 The original and current rule
Each annotation has exactly two stored values. original is what the model produced and never changes. current is what the user wants in the final dataset. Nothing else is kept: there is no per-edit history.
What happens
original
current
status
Model produced it, user did nothing
model output
same as original
unchanged
User changes a box or a label
model output
new value
edited
User changes it again
model output
newer value
edited
User resets the annotation
model output
same as original
unchanged
User deletes a model annotation
model output
null
deleted
User restores a deleted annotation
model output
same as original
unchanged
User draws a new box
null
new value
added
User deletes a box they added
row is removed
A deleted model annotation keeps its row so the original is not lost and the deletion can be undone. A deleted user-added box has no original to preserve, so its row is removed.
annotation lifecycle · 5 states
Only annotations the model produced can return to their original. A box the user added has no original, so deleting it removes the row.
7.2 Review rules
The original is immutable. The service layer never writes it after creation, and a database trigger rejects updates to original.
Autosave with conflict detection. Each change is sent as a small patch carrying the annotation’s updated_at it was based on. If it no longer matches, the API answers 409 and the UI reloads that item.
One reviewer per run. Only the run owner can edit. An admin can view but not change another user’s annotations.
Reviewed means seen after the last change. Marking an item reviewed sets its review status to reviewed. Any later edit sets it back to pending.
Run review status. not_started until the first edit or reviewed item, then in_progress. The user can mark the run reviewed only when every succeeded item is reviewed. Failed items are excluded.
Single-label text rule. A text item has exactly one non-deleted label. Changing the label edits that annotation. The UI never offers “add” or “delete” for text labels.
7.3 Image review screen
Capability
Detail
Canvas
Zoom and pan. Draw a box by dragging. Select, move, and resize with handles. Delete. Change class from a dropdown or with number keys.
Class display
Each class has a colour and the label is always written next to the box, so colour is never the only cue.
Confidence filter
A slider hides boxes below a threshold. This only changes the view, never the data.
Show original
A toggle draws the model’s original box as a dashed outline beside an edited one.
Item list
Thumbnails with status badges. Filter by review status, class, and edited or not. Sort by lowest confidence.
Large images
The browser displays a scaled copy. All stored coordinates stay in original pixels.
Undo and redo
Client-side, for the current session on the open item.
Proposed keyboard shortcuts:
Key
Action
J / K or arrow keys
Next or previous item
B
Start drawing a box
Delete
Delete the selected box
1 to 9
Set the selected box to that class
Enter
Mark the item reviewed and go to the next
R
Reset the item to the original predictions
O
Toggle the original overlay
Ctrl+Z, Ctrl+Shift+Z
Undo, redo
7.4 Text review screen
Capability
Detail
Table
Row number, text (truncated, expandable), predicted label, confidence bar, final label (dropdown), status. 50 rows per page, loaded server-side.
Default order
Lowest confidence first. Rows below low_confidence_threshold are highlighted.
Filters
By label, by status, by low confidence, and a text search.
Bulk actions
Accept all rows above a chosen confidence. Set one label on all selected rows.
Keyboard
Arrow keys move between rows, number keys set a label, Enter accepts the row.
7.5 Review quality signals
Because the original and the final value are both stored, the platform can show how often a model version was corrected. These numbers use reviewed items only and are proxies for quality, not measured accuracy.
Signal
Definition
Acceptance rate
unchanged divided by all model annotations (unchanged, edited, deleted)
Edit rate
edited divided by all model annotations
Deletion rate
deleted divided by all model annotations (a proxy for false positives)
Additions per item
Count of added annotations divided by reviewed items (a proxy for misses)
Label change rate (text)
Share of reviewed items whose final label differs from the predicted label
Admins see these per model version on the model page.
8. Export
8.1 Rules
An export is a snapshot of the current values at the moment of the request. Annotations with status deleted are left out.
Scope reviewed_only includes only items marked reviewed. Scope all includes every succeeded item, reviewed or not.
Failed items are never exported as data. They are listed in the manifest.
The file is built by the worker, stored with a SHA-256 checksum, and expires (default 30 days, decision D10).
Each export contains a manifest.json so a dataset can be traced back to its source.
8.2 Formats
Format
Applies to
Contents
YOLO
Image
labels/{name}.txt per image with lines class cx cy w h normalized to 0–1, data.yaml with class names, manifest.json, and images/ when include_files is set. Images without boxes get an empty file.
COCO
Image
annotations.json with images, annotations (bbox as [x, y, width, height] in pixels, area, iscrowd 0), and categories (ids start at 1), plus manifest.json and optional images.
JSON
Image, text
One file in the canonical shape with the original and final value of every annotation, so nothing is lost.
CSV
Text
The user’s original columns plus predicted_label, final_label, confidence, review_status, and changed.
Class order in YOLO and category order in COCO follow the label map of the model version that produced the run.
8.3 Manifest example
{  "export_id": "c8b1…",  "created_at": "2026-12-01T10:15:00Z",  "run_id": "4f2a…",  "dataset": { "name": "Road survey batch 3", "item_count": 212 },  "model": { "name": "Road damage detector", "version": "1.2.0", "artifact_sha256": "9d3e…" },  "scope": "reviewed_only",  "format": "yolo",  "labels": { "0": "D00", "1": "D10", "2": "D20", "3": "D40" },  "counts": { "exported_items": 198, "failed_items": 3, "skipped_unreviewed": 11 }}
9. API design
9.1 Conventions
Base path /api/v1. JSON bodies and responses, except file upload (multipart) and download (binary).
Authentication by httpOnly cookie. State-changing requests also carry a CSRF header. Admin endpoints live under /api/v1/admin.
Timestamps are ISO 8601 in UTC. Identifiers are UUIDs.
Lists use cursor pagination: ?limit=50&cursor=…. Default limit 50, maximum 200.
Errors use one shape: {"error": {"code": "dataset_invalid", "message": "…", "details": {}, "request_id": "…"}}.
Long operations return 202 Accepted with the resource, whose status the client polls.
Creating a run accepts an optional Idempotency-Key header so a retried request does not create two runs.
9.2 Endpoints
Method and path
Role
Purpose
POST /auth/register
Guest
Create an account
POST /auth/login, POST /auth/logout
Guest, any
Start and end a session
GET /auth/me
Any
Current user and role
GET /models
User
Active models with their active versions, labels, and expected input
GET /models/{id}
User
One model with version details
GET /datasets, GET /datasets/{id}
User
List own datasets, show one with validation report
POST /datasets
User
Upload a ZIP or CSV (multipart). Returns 202
PATCH /datasets/{id}
User
Rename, choose the text column, extend expiry
DELETE /datasets/{id}
User
Delete the dataset and everything derived from it
GET /datasets/{id}/items
User
Paginated items with thumbnail or text preview
POST /runs
User
Create a run from a dataset and a model version. Returns 202
GET /runs, GET /runs/{id}
User
List and inspect runs, including progress
GET /runs/{id}/events
User
Run timeline
POST /runs/{id}/cancel
User
Cancel a queued or running run
POST /runs/{id}/retry-failed
User
Requeue failed items
GET /runs/{id}/items
User
Items with annotations. Filters: review_status, label, min_confidence, edited. Sort: confidence, ordinal
GET /runs/{id}/items/{item_id}
User
One item with all annotations, original and current
POST /runs/{id}/items/{item_id}/annotations
User
Add an annotation (status = added)
PATCH /annotations/{id}
User
Edit current. Body carries expected_updated_at
DELETE /annotations/{id}
User
Delete an annotation (tombstone, or remove if user-added)
POST /annotations/{id}/reset
User
Restore to the original
POST /runs/{id}/items/{item_id}/reset
User
Reset the whole item
POST /runs/{id}/items/{item_id}/review
User
Mark an item reviewed or pending
POST /runs/{id}/bulk-accept
User
Accept all items above a confidence
POST /runs/{id}/mark-reviewed
User
Mark the run reviewed
GET /runs/{id}/stats
User
Review quality signals for the run
POST /runs/{id}/exports, GET /runs/{id}/exports
User
Request and list exports
GET /exports/{id}, GET /exports/{id}/download
User
Export status and file
GET /admin/adapters
Admin
Available adapters and their configuration schemas
POST /admin/models, POST /admin/models/{id}/versions
Admin
Register a model, add a version (multipart)
POST /admin/model-versions/{id}/activate, .../retire
Admin
Change version status
GET /admin/users, POST /admin/users, PATCH /admin/users/{id}
Admin
Manage users
GET /admin/runs, GET /admin/stats
Admin
Cross-user visibility and system numbers
GET /admin/audit-logs
Admin
Filterable audit log
GET /health, GET /ready
Public
Liveness and readiness
9.3 Example payloads
Create a run:
// POST /api/v1/runs{ "dataset_id": "7b1c…", "model_version_id": "a93f…", "params": { "conf_threshold": 0.3 } }
// 202 Accepted{  "id": "4f2a…",  "status": "queued",  "review_status": "not_started",  "items_total": 212,  "items_done": 0,  "items_failed": 0,  "model_version": { "model": "Road damage detector", "version": "1.2.0" }}
Edit a box:
// PATCH /api/v1/annotations/e5d0…{  "expected_updated_at": "2026-12-01T10:12:44Z",  "current": {    "label_id": 1, "label": "D10",    "box": { "x_min": 118.0, "y_min": 236.5, "x_max": 390.2, "y_max": 405.0 }  }}
10. Security and privacy
10.1 Authentication and sessions
Passwords are hashed with Argon2id. The minimum length is 10 characters. Plain-text passwords are never logged.
A successful login sets a JWT in an httpOnly, secure, SameSite=Lax cookie. The token lasts 30 minutes and is re-issued on activity up to an absolute limit of 8 hours.
The API loads the user on every request, so deactivation and role changes apply immediately.
Login, registration, and password reset endpoints are rate limited per client IP address and per account name. Behind the bundled Nginx proxy, the API uses the proxy-overwritten `X-Real-IP` header; Nginx also applies its own IP limit. Reset requests return the same response for known and unknown accounts and use single-use expiring tokens stored as hashes. Production reset links are delivered by email; the token is in the URL fragment so it is not sent in HTTP requests or access logs. Development may return a one-time token in the response when SMTP is not configured, and tokens are never logged. Bootstrap admin credentials are supplied only to the migration/seed service, not the API.
State-changing requests require a CSRF header in addition to the cookie. CORS allows only the web origin.
10.2 Authorization
Every query on user data is filtered by owner. A request for another user’s resource returns 404, not 403, so existence is not revealed. Admin access to other users’ data is read-only and is recorded in the audit log.
Capability
Guest
Demo
User
Admin
Register, log in
Yes
Upload dataset
Small only
Yes
Yes
Create run
One active run, small datasets
Yes
Yes
Review and edit own annotations
Yes
Yes
Yes
Export own results
Yes
Yes
Yes
View other users’ runs and datasets
Read-only
Register models, add and activate versions
Yes
Manage users and roles
Yes
View the audit log
Yes
10.3 Upload hardening
The reverse proxy enforces a maximum request size. The API enforces the item, row, and cell limits again.
File type is decided by decoding, never by extension or Content-Type.
ZIP files are read member by member with limits on member count, uncompressed size, and compression ratio. Names are sanitized and path separators removed, so path traversal is impossible. Nested archives and symbolic links are rejected.
Images have a pixel limit before decoding to prevent decompression bombs.
CSV text is treated as data only. Cells starting with =, +, -, or @ are prefixed with an apostrophe in CSV exports to prevent spreadsheet formula injection.
Uploaded files are stored under generated names, never under user-supplied names.
10.4 Model artifact safety
Only ONNX files are accepted. Pickle, PyTorch checkpoint, and similar formats are refused because loading them can execute code.
Admins upload artifacts, never code. Adapters are part of the repository and go through code review.
ONNX files that reference external data files outside their own folder, or custom operators, are rejected during validate_artifact.
The worker runs as a non-root user, mounts model files read-only, and has no outbound network access.
Every artifact has a recorded SHA-256 checksum, checked again when a run loads it.
10.5 Platform protections
TLS everywhere outside local development. HSTS, a restrictive Content Security Policy, and X-Content-Type-Options are set by the proxy.
Separate database roles: the API role, the worker role, and a read-only maintenance role. The audit table grants only INSERT and SELECT to the API and worker roles. Schema migrations run in a one-shot service with privileged credentials. The worker has no outbound network access and mounts model artifacts read-only.
Files are served only through the API after an ownership check. Storage paths are never exposed.
Secrets come from environment variables or secret files and are never committed.
Logs contain identifiers, not dataset content, passwords, or tokens.
10.6 Threats and mitigations
Threat
Mitigation
Malicious ZIP (bomb, traversal)
Streaming read with size, ratio, and count limits. Sanitized names.
Malicious or corrupt image
Decode with limits in the worker. Item-level failure only.
Malicious model file
ONNX only, validated, no custom operators, worker without network.
Access to another user’s data
Owner filter on every query, 404 on foreign ids, tests for the access matrix.
Account takeover
Argon2id, rate limits, short-lived tokens, optional email verification later.
Resource exhaustion
Upload limits, run concurrency limit, per-item timeouts, demo quotas.
Tampering with the audit trail
Insert-only database privilege, no update path in the application.
Data left behind
Expiry jobs for datasets, exports, and demo data. User-initiated delete.
10.7 Privacy and retention
Users own their datasets, runs, and exports and can delete them at any time. Deletion removes files and derived rows.
Defaults: datasets and exports expire after 30 days unless extended, and demo data after 24 hours.
Admins see metadata by default. Opening another user’s items for review is a read-only action that creates an audit event.
11. Audit, history, and observability
11.1 Three kinds of records
Record
Audience
Lifetime
Purpose
Run events
The run owner
Deleted with the run
Timeline of what happened to one run
Audit log
Admins only
Kept after deletions, default 12 months
Accountability: who did what, and what was denied
Application logs
Operators
Rotated
Debugging and monitoring
11.2 Audit event catalogue
Category
Actions
Authentication
auth.register, auth.login, auth.login_failed, auth.logout, auth.password_reset
User administration
user.create, user.role_change, user.deactivate
Model administration
model.create, model_version.upload, model_version.activate, model_version.retire
Data lifecycle
dataset.upload, dataset.invalid, dataset.delete, dataset.expire, dataset.extend
Runs
run.create, run.cancel, run.retry, run.reviewed
Review
review.saved (summarized, see below)
Exports
export.request, export.download
Access
access.denied, admin.view_user_data
Because only the original and final values are kept, review activity is summarized. While a user edits, the server emits at most one review_saved run event and one review.saved audit event per run in a rolling window (default 5 minutes). The event carries counts of edited, added, and deleted annotations at that moment, not each change.
11.3 Logging
Structured JSON logs with a request id, user id, route, status, and duration. The request id is returned to the client in an X-Request-Id header and in error bodies so a user report can be traced.
11.4 Health and metrics
GET /health reports that the process is alive. GET /ready checks the database and the storage volume.
Metrics worth tracking: queue depth, runs by status, items per second, inference time (median and 95th percentile) per adapter, failure rate per adapter, upload sizes, storage used, and export build time.
The admin dashboard shows queue depth, recent runs, failures, and storage use. A Prometheus endpoint can be added later.
12. Deployment and operations
12.1 Services
Service
Image
Purpose
Volumes
web
Nginx serving the built SPA and proxying /api
TLS, size limits, static files
none
api
Python application, FastAPI
REST API
/data
worker
Same Python image, different command
Runs, ingestion, exports, scheduler
/data
db
PostgreSQL 16
System of record
database volume
12.2 Configuration
All settings are environment variables with documented defaults.
Variable
Meaning
DATABASE_URL
Connection string for the API application role (`aw_app`)
WORKER_DATABASE_URL
Connection string for the worker role (`aw_worker`)
MIGRATION_DATABASE_URL
Privileged connection used only by the one-shot migration service
APP_DB_PASSWORD, WORKER_DB_PASSWORD, MAINTENANCE_DB_PASSWORD
Passwords assigned to the non-superuser runtime roles during migration
DATA_DIR
Root of the storage volume
SECRET_KEY
Signing key for tokens
ALLOWED_ORIGINS
Origins allowed by CORS
MAX_UPLOAD_MB, MAX_IMAGES, MAX_ROWS, MAX_TEXT_CHARS
Upload limits from section 2.4
WORKER_CONCURRENCY
Runs processed at once per worker
HEARTBEAT_SECONDS, STALL_SECONDS
Heartbeat interval and stall limit
ITEM_TIMEOUT_SECONDS
Per-item processing limit
DATASET_TTL_DAYS, EXPORT_TTL_DAYS, DEMO_TTL_HOURS, RETENTION_BATCH_SIZE, MAINTENANCE_INTERVAL_SECONDS
Retention
BOOTSTRAP_ADMIN_EMAIL, BOOTSTRAP_ADMIN_PASSWORD
Creates the first admin when no admin exists; supplied only to the migration/seed service
AUTH_RATE_LIMIT_IP_ATTEMPTS, AUTH_RATE_LIMIT_ACCOUNT_ATTEMPTS, AUTH_RATE_LIMIT_WINDOW_SECONDS
Authentication throttling
PASSWORD_RESET_TOKEN_MINUTES
Password reset lifetime
SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, SMTP_FROM_EMAIL, PUBLIC_BASE_URL
Password reset delivery
COOKIE_SECURE
Secure session cookie flag
MAX_ZIP_MEMBERS
Maximum ZIP member count
BACKUP_RETENTION_DAYS
Backup rotation period
LOG_LEVEL
Logging verbosity
12.3 Repository layout
annotation-wizard/  backend/    app/      api/          routers: auth, models, datasets, runs, review, exports, admin      core/         config, security, errors, logging      db/           ORM models, session, Alembic migrations      services/     datasets, runs, review, exports, audit      worker/       main loop, claiming, scheduler      adapters/     base.py, registry.py, yolo_detection/, onnx_text_classifier/      storage/      StorageBackend interface, local backend    tests/  frontend/    src/            pages, components (BoxEditor, LabelTable), API client  docker/           Dockerfiles, nginx.conf  docs/  docker-compose.yml
12.4 Build, release, and migrations
Continuous integration runs lint, type checks, and tests, then builds images tagged with the commit hash.
A release runs alembic upgrade head before the new API and worker start.
Migrations follow expand then contract: a release never removes a column the previous release still reads. This keeps a one-step rollback safe.
12.5 Backup and recovery
A nightly database dump and a snapshot of all storage volumes, kept for 14 days (configurable). Back up PostgreSQL and storage consistently while API and worker writes are paused.
A restore drill before the first real deployment, and again after any storage change.
Exports can be excluded from backups because they can be rebuilt from annotations.
12.6 Runbook topics
Stuck run, full disk, adapter failure after a deploy, lost admin access, and secret rotation are documented in docs/RUNBOOK.md.
13. Testing strategy
Level
What it covers
Notes
Unit
Adapter pre- and post-processing against golden fixtures, letterbox and coordinate maths, export writers, annotation state rules
Tiny ONNX models are kept in the repository as fixtures
Service
Run state machine, claiming under concurrency, recovery after a simulated crash, retry of failed items, original immutability
Real PostgreSQL in the test run
API
Authentication, the access matrix, 404 on foreign ids, validation errors, pagination
Table-driven tests from the matrix in section 10.2
Security
Zip bomb, path traversal, corrupt image, oversized CSV, pickle upload rejected, formula injection in CSV
One test per threat in section 10.6
Integration
Docker Compose: upload, run, review, export with the tiny models
Runs in continuous integration
Frontend
Box editor coordinate maths, label table behaviour
Component tests
End to end
Register, upload, run, edit, export for both model types
Playwright, desktop browsers
Performance smoke
500-image dataset ingestion and run, review page load
Compared with the targets in section 2.3
Target: at least 70 percent line coverage on core services and adapters.
14. Implementation roadmap
Each phase ends in something that works from the browser and passes its own acceptance check. Effort is deliberately not estimated in days, because it depends on how much of the existing road-damage code can be reused.
roadmap · 8 phases with gates
The same plan as a sequence of gates. Phase 3 is where the adapter contract meets a second model type.
Phase
Goal
Main deliverables
Done when
0
Contracts
Adapter interface, annotation schema, run state machine, API outline, interface stubs
Both planned adapters can be described fully against the interface on paper
1
Foundation and first adapter
Repository, Compose setup, migrations, storage service, adapter registry, road-damage detector as adapter 1, minimal authentication, dataset upload and ingestion, queued runs with progress
A user uploads a ZIP, starts a run, and sees predictions
2
Image review and export
Annotations table with original and current, box editor, filters, autosave, mark reviewed, YOLO, COCO, and JSON exports, cancel and retry
Edits never change original (tested), and an exported YOLO set passes a format check
3
Text adapter
Text adapter, CSV ingestion with column choice, label table, bulk accept, CSV and JSON exports
The text adapter is added without changing core code beyond registration
4
Roles and registry
Admin console, model and version management with smoke test, user management, demo role and limits
An admin registers a new version and a user runs it without a deploy
5
History and audit
Run timeline, audit log with filters, insert-only privileges, summarized review events
Audit entries cannot be changed through the application role
6
Hardening and operations
Rate limits, retention jobs, backups and restore drill, metrics, security tests, password reset, final documentation
Security test suite passes and a restore drill succeeds
7
Later
Third adapter, multi-label text, segmentation, shared reviews, S3-compatible storage, Redis queue
Chosen after real use
15. Risks and open decisions
15.1 Risks
Risk
Impact
Mitigation
The abstraction is wrong because it was designed around one model
Rework of core code
Second adapter in Phase 3, interface designed against two cases in Phase 0
Scope grows beyond what one person can finish
Project stalls
Fixed non-goals, must and should priorities, working software at the end of every phase
Slow inference blocks users
Poor experience
Background worker, progress reporting, per-item timeouts, light models only
The box editor is slow on large images
Review becomes tedious
Scaled display copy, thumbnails, paginated item list, canvas rendering
Label map and model output disagree
Wrong labels in the dataset
Validate at registration, smoke test, store label names with annotations
Uploads or models used as an attack path
Compromised host
Section 10 controls, ONNX only, worker without network
Single machine fails
Data loss, downtime
Backups, restore drill, runbook
Hard to maintain alone
Bugs, drift
Tests per phase, short documentation for every adapter
15.2 Open decisions
#
Question
Recommended default
Decide in
1
Where is it hosted and for whom
One small server with Compose, a handful of users
Phase 6
2
Email delivery for password reset
SMTP delivery in production; return a non-logged development reset token without SMTP
Phase 6
3
Which text model ships first
A small exported classifier with three or four labels
Phase 3
4
Final upload limits
Values in section 2.4
Phase 1
5
How demo access is granted
A demo role with quotas and automatic purge
Phase 4
6
Audit log retention
12 months
Phase 5
7
Can admins open user items for review
Yes, read-only, with an audit event
Phase 4
8
Project name and license
Not decided
Before any public release
Appendix A. Requirement traceability
Phase
Requirements delivered
1
AUTH-01, AUTH-02, AUTH-03, DAT-01 to DAT-05, JOB-01 to JOB-05, JOB-08, MOD-06 (models seeded by script)
2
REV-01, REV-02, REV-04, REV-05, REV-06, REV-09, EXP-01 (image formats), EXP-02, EXP-03, EXP-04, JOB-06, JOB-07
3
REV-03, REV-07, REV-08, EXP-01 (text formats)
4
AUTH-04, AUTH-06, MOD-01 to MOD-05, MOD-07, ADM-01, ADM-02
5
AUD-01 to AUD-04, JOB-09 (events are recorded from Phase 1, the timeline view arrives here)
6
AUTH-05, DAT-06, EXP-05, non-functional hardening
Appendix B. Revision history
Version
Date
Change
1.0
December 2026
Functional requirements for the generalized platform
1.1
December 2026
Technical documentation: scope narrowed to image and text, original and final annotation versions only, architecture, data model, adapter contract, pipeline, API, security, testing, roadmap
