# Roadmap

## Issue #4 — Skills and MCP managers: Epic E0 (planning)

- Establish native harness capabilities and ownership boundaries for Skills and MCP inventories.
- Design shared registry, persistence, locking, backup and rollback infrastructure with cross-platform, non-destructive operations that preserve user configuration.
- Record plugin-origin resources as read-only (`origin: plugin`); their lifecycle belongs exclusively to the native harness plugin mechanism.
- Coordinate OpenCode boundaries with the Axurion OpenCode maintainer; do not duplicate plugin management.
- `axurion mcp` is a direct OpenCode passthrough, not a cross-harness MCP manager; OpenCode owns its configuration and lifecycle.
- Skills and MCP MVP implementation remains pending separate approval. This entry does not implement either manager.

```mermaid
flowchart TD
    A["Request: astra-coding"] --> B["Identify reasoning level"]
    B --> C["Select model chain"]
    C --> D{"Existing session?"}

    D -->|Yes| E{"Is the binding still available?"}
    D -->|No| F["Quota-Aware Routing"]

    E -->|Yes| G["Keep model and credential"]
    E -->|No| F

    F --> H["Check eligible credentials"]
    H --> I{"Weekly quota available?"}

    I -->|No| N["Next credential"]
    I -->|Yes| J{"5-hour quota available?"}

    J -->|No| N
    J -->|Yes| K["Prioritize the nearest weekly reset"]

    N --> O{"Are there other credentials?"}
    O -->|Yes| H
    O -->|No| P["Next model in the chain"]
    P --> H

    K --> L["Run inference"]
    G --> L

    L --> M{"Success?"}
    M -->|Yes| Q["Update session affinity"]
    M -->|Recoverable failure| N
    M -->|Non-recoverable failure| R["Return error"]

    Q --> S["Log usage and routing"]
    S --> T["Return response to the harness"]
```