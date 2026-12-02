# Annotation Wizard: diagrams (Mermaid)

Text versions of the diagrams in `SPEC.md`. They render in GitHub, VS Code (with a Mermaid extension), and most Markdown viewers.

## 1. System architecture

```mermaid
flowchart TB
    Browser["Web app (React SPA)"] -->|HTTPS| Proxy["Reverse proxy<br/>TLS, upload size limits, static files"]
    subgraph Host["Docker Compose host"]
        Proxy --> API["API server (FastAPI)<br/>auth, REST, access checks"]
        API --> Adapters["Adapters and ONNX Runtime<br/>image detection, text classification<br/>registry in code, used by both"]
        Worker["Worker<br/>claims runs and exports, five stages<br/>scheduler: expiry, stall recovery"] --> Adapters
        API --> DB[("PostgreSQL<br/>users, models, datasets, runs,<br/>annotations, exports, events, audit")]
        Worker --> DB
        API --> Files[("File storage<br/>datasets, model artifacts, exports")]
        Worker --> Files
    end
```

## 2. Entity-relationship diagram

`audit_logs` has no foreign keys by design, so its records outlive the rows they describe.

```mermaid
erDiagram
    USERS ||--o{ DATASETS : owns
    USERS ||--o{ RUNS : owns
    USERS ||--o{ EXPORTS : requests
    MODELS ||--o{ MODEL_VERSIONS : has
    MODEL_VERSIONS ||--o{ RUNS : "used by"
    DATASETS ||--o{ DATASET_ITEMS : contains
    DATASETS ||--o{ RUNS : "processed by"
    RUNS ||--o{ RUN_ITEMS : has
    DATASET_ITEMS ||--o{ RUN_ITEMS : "processed as"
    RUN_ITEMS ||--o{ ANNOTATIONS : has
    RUNS ||--o{ EXPORTS : produces
    RUNS ||--o{ RUN_EVENTS : logs

    USERS {
        uuid id PK
        text email UK
        text password_hash
        text display_name
        text role "admin, user, demo"
        boolean is_active
        timestamptz created_at
        timestamptz last_login_at
    }
    MODELS {
        uuid id PK
        text slug UK
        text name
        text description
        text task_type "image_detection, text_classification"
        text adapter_key
        boolean is_active
        uuid created_by FK
        timestamptz created_at
    }
    MODEL_VERSIONS {
        uuid id PK
        uuid model_id FK
        text version "unique with model_id"
        text artifact_path
        text artifact_sha256
        jsonb label_map
        jsonb config
        text status "draft, active, retired"
        uuid created_by FK
        timestamptz created_at
        timestamptz activated_at
    }
    DATASETS {
        uuid id PK
        uuid owner_id FK
        text name
        text data_type "image, text"
        text status "uploading, validating, ready, invalid, deleted"
        text source_filename
        int item_count
        bigint size_bytes
        text text_column
        jsonb validation_report
        timestamptz created_at
        timestamptz expires_at
    }
    DATASET_ITEMS {
        uuid id PK
        uuid dataset_id FK
        int ordinal "unique with dataset_id"
        text storage_key
        text text_content
        jsonb metadata
        text sha256
    }
    RUNS {
        uuid id PK
        uuid owner_id FK
        uuid dataset_id FK
        uuid model_version_id FK
        text status "queued, running, completed, completed_with_errors, failed, cancelled"
        text review_status "not_started, in_progress, reviewed"
        jsonb params
        int items_total
        int items_done
        int items_failed
        text error_summary
        text claimed_by
        timestamptz heartbeat_at
        timestamptz queued_at
        timestamptz started_at
        timestamptz finished_at
    }
    RUN_ITEMS {
        uuid id PK
        uuid run_id FK
        uuid dataset_item_id FK
        text status "pending, processing, succeeded, failed"
        text error_message
        int inference_ms
        text review_status "pending, reviewed"
        uuid reviewed_by FK
        timestamptz reviewed_at
    }
    ANNOTATIONS {
        uuid id PK
        uuid run_item_id FK
        text kind "bbox, label"
        jsonb original "never updated"
        jsonb current "null when deleted"
        text status "unchanged, edited, added, deleted"
        numeric confidence
        smallint schema_version
        uuid updated_by FK
        timestamptz updated_at
    }
    EXPORTS {
        uuid id PK
        uuid run_id FK
        uuid requested_by FK
        text format "yolo, coco, json, csv"
        text scope "all, reviewed_only"
        boolean include_files
        text status "queued, running, ready, failed, expired"
        text file_path
        text file_sha256
        bigint size_bytes
        int item_count
        text error_message
        timestamptz created_at
        timestamptz expires_at
    }
    RUN_EVENTS {
        bigint id PK
        uuid run_id FK
        text event_type
        text message
        jsonb payload
        timestamptz created_at
    }
    AUDIT_LOGS {
        bigint id PK
        timestamptz occurred_at
        uuid actor_id "no foreign key"
        text actor_role
        text action
        text entity_type "no foreign key"
        text entity_id
        text outcome "success, denied, error"
        inet ip_address
        text user_agent
        jsonb details
    }
```

## 3. Run state machine

Review status is a separate field and never changes these states.

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running : worker claims
    queued --> cancelled : user cancels
    running --> completed : every item succeeded
    running --> completed_with_errors : some items failed
    running --> failed : adapter error or no success
    running --> cancelled : user cancels
    running --> queued : no heartbeat, requeue
    completed_with_errors --> queued : retry failed items
    completed --> [*]
    completed_with_errors --> [*]
    failed --> [*]
    cancelled --> [*]
```

## 4. Annotation lifecycle

Only annotations produced by the model can return to their original. A user-added annotation has no original, so deleting it removes the row.

```mermaid
stateDiagram-v2
    state "row removed" as removed
    [*] --> unchanged : model output
    [*] --> added : user draws a box
    unchanged --> edited : edit
    edited --> edited : edit again
    edited --> unchanged : reset
    unchanged --> deleted : delete
    edited --> deleted : delete
    deleted --> unchanged : restore
    added --> added : edit
    added --> removed : delete
    removed --> [*]
```

## 5. End-to-end activity

```mermaid
flowchart TD
    subgraph User
        A["Upload dataset"]
        D["Read validation report"]
        E["Choose model, options"]
        I["Review and correct"]
        J["Mark run reviewed"]
        K["Request export"]
        M["Download export"]
    end
    subgraph Platform["Platform (API)"]
        B["Validate, ingest items"]
        C{"Valid?"}
        F["Create run (queued)"]
    end
    subgraph Worker
        G["Claim and process run<br/>per item: infer, save<br/>failures are logged"]
        H["Set final run status"]
        L["Build export snapshot"]
    end
    A --> B --> C
    C -- no --> D -- fix and re-upload --> A
    C -- yes --> E --> F --> G --> H --> I --> J --> K --> L --> M --> Z(["Done"])
```

## 6. Run execution sequence

```mermaid
sequenceDiagram
    participant Browser
    participant API
    participant DB as PostgreSQL
    participant Worker
    participant Adapter
    Browser->>API: POST /runs
    API->>DB: insert run, run items
    API-->>Browser: 201 Created, run id
    Worker->>DB: claim queued run (SKIP LOCKED)
    Worker->>Adapter: load model
    loop each item
        Worker->>Adapter: process item
        Worker->>DB: save results
    end
    Worker->>DB: final status, events
    Browser->>API: GET /runs/:id (poll)
    API->>DB: read status
    API-->>Browser: status, progress
```

## 7. Adapter classes

```mermaid
classDiagram
    class WorkerAndAPI
    class AdapterRegistry {
        +register(key, adapter_class)
        +get(adapter_key) Adapter
    }
    class Adapter {
        <<interface>>
        +adapter_key
        +task_type
        +data_type
        +annotation_kind
        +export_formats
        +config_schema() dict
        +validate_artifact(path, label_map, config)
        +smoke_test(session)
        +validate_upload(upload, options) ValidationReport
        +ingest(upload, options) Iterable~NewItem~
        +load(artifact_path, label_map, config) ModelSession
        +preprocess(item, session) Any
        +infer(batch, session) Any
        +postprocess(raw, item, session, params) list~Annotation~
        +export(fmt, run, items, out_dir) ExportResult
    }
    class YoloDetectionAdapter {
        task_type = image_detection
        annotation_kind = bbox
    }
    class OnnxTextClassifierAdapter {
        task_type = text_classification
        annotation_kind = label
    }
    class ModelSession {
        onnx_session
        label_map
        config
        tokenizer
    }
    class Annotation {
        kind
        original
        current
        status
        confidence
    }
    WorkerAndAPI --> AdapterRegistry : uses
    AdapterRegistry --> Adapter : resolves by key
    Adapter <|.. YoloDetectionAdapter
    Adapter <|.. OnnxTextClassifierAdapter
    Adapter ..> ModelSession : load creates
    Adapter ..> Annotation : postprocess returns
```

## 8. Use cases

```mermaid
flowchart LR
    Guest(["Guest"])
    User(["User (includes demo user, with quotas)"])
    Admin(["Admin (plus all user rights)"])
    subgraph System["Annotation Wizard"]
        U0(["Register and sign in"])
        U1(["Upload dataset"])
        U2(["Create run"])
        U3(["Review and correct predictions"])
        U4(["Export results"])
        U5(["Delete own data"])
        A1(["Manage models and versions"])
        A2(["Manage users and roles"])
        A3(["View audit log"])
        A4(["View all runs (read-only)"])
    end
    Guest --- U0
    User --- U1
    User --- U2
    User --- U3
    User --- U4
    User --- U5
    Admin --- A1
    Admin --- A2
    Admin --- A3
    Admin --- A4
```

## 9. Roadmap

```mermaid
flowchart LR
    P0["Phase 0: Contracts<br/>Gate: both adapters fit the interface on paper"]
    P1["Phase 1: Foundation and first adapter<br/>Gate: upload a ZIP, run it, see predictions"]
    P2["Phase 2: Image review and export<br/>Gate: original never changes (tested), YOLO export validates"]
    P3["Phase 3: Text adapter<br/>Gate: added without changing core beyond registration"]
    P4["Phase 4: Roles and registry<br/>Gate: admin adds a version, user runs it, no deploy"]
    P5["Phase 5: History and audit<br/>Gate: audit entries cannot be changed by the app role"]
    P6["Phase 6: Hardening and operations<br/>Gate: security tests pass, restore drill succeeds"]
    P7["Phase 7: Later<br/>Chosen after real use"]
    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 -.-> P7
```
