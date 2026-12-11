# VideoAgent Models Document

| Attribute | Value |
| --- | --- |
| Document version | v1.0 |
| Updated | 2026-11-21 |
| Scope | Video generation providers, planner and vision review, media storage, configuration and troubleshooting |

This is the single entry point for provider documentation: video generation, LLM,
visual review and media storage live here instead of being spread across files.

## 1. Overview

| Provider | Transport | Capabilities | Auth | Configuration prefix |
| --- | --- | --- | --- | --- |
| `mock` | In-process | Text-to-video, image-to-video (bundled sample media) | None | — |
| `pippit` | CLI subprocess | Text/image-to-video, task queries, credit balance | Server-owned CLI login | `VIDEOAGENT_PIPPIT_*` |
| `kling` | CLI or MCP | Text/image-to-video, motion control, ordered multimodal references | China-region CLI OAuth or per-user MCP token | `VIDEOAGENT_KLING_*` |
| `wanx` | HTTP (DashScope) | Text/image-to-video, multi-shot narration | Server API key | `VIDEOAGENT_WANX_*` |
| `happywan` | HTTP (Model Studio workspace) | All-in-one references, text/image-to-video, up to 45s per clip | Server API key + workspace domain | `VIDEOAGENT_HAPPYWAN_*` |
| `comfyui` | HTTP (ComfyUI) | Allowlisted text/image-to-video workflows | API key at the reverse proxy | `VIDEOAGENT_COMFYUI_*` |

The planner and visual review speak the OpenAI-compatible protocol (DeepSeek, Qwen,
and others), and media storage has `local` and `oss` backends. Credentials only ever
come from environment variables or `.env`; they never enter the code or the repository.

## 2. Resolution order

1. `VIDEOAGENT_VIDEO_PROVIDER` selects the default provider (`mock`, `pippit`, `kling`, `wanx`, `happywan`, `comfyui`).
2. A `Provider/Model` tag in the project brief (for example `Wanx/Wan 2.6`) overrides it.
3. An explicit `provider` sent by the client during estimate or generation overrides both.
4. `mock` short-circuits to the in-process provider and touches no external service.
5. Under `auto`, an unconnected Kling falls back to Mock when fallback is allowed, and
   the UI says so.

### 2.1 Model catalogue and UI selection

Models are no longer baked into the frontend: `GET /api/v1/providers/models` returns one
catalogue (`provider`, `model`, `label`, `display`, `kind`). The workspace video and image
pickers load it on mount and fall back to the bundled catalogue when the API is
unreachable. `Provider/Label` tags in a project brief resolve through the same catalogue.

Operators can change the catalogue without code:

```env
# Append models (JSON array; kind is video or image)
VIDEOAGENT_EXTRA_MODELS=[{"provider":"wanx","model":"wan2.2-t2v-plus","label":"Wan 2.2 Plus"}]
# Hide defaults by model id or "Provider/Label"
VIDEOAGENT_DISABLED_MODELS=["kling-video-v2_5"]
```

The static GitHub Pages landing site has no API and keeps the bundled catalogue.

### 2.2 Auto recommendation

The composer's Auto no longer picks a model at project creation. At the shot stage the
user fills in the options and the server recommends a model:

| Input | Meaning |
| --- | --- |
| `generation_mode` | text-to-video / image-to-video |
| `duration_seconds` | 1–30 seconds |
| `aspect_ratio` | 16:9, 21:9, 9:16, 1:1, … |
| `reference_image_count` | number of reference images |
| `audio_enabled` | whether audio is required |
| `preference` | `budget`, `balanced`, `quality` |

Routing first hard-filters by capability (mode, maximum duration, native ratio, reference
slots, audio, provider availability), then scores the survivors by preference (cost,
quality tier, parameter fit) and returns the best pick plus alternatives:

```json
{
  "recommended": {
    "provider": "wanx",
    "model": "wan2.7-t2v",
    "display": "Wanx/Wan 2.7",
    "estimated_credits": 5,
    "score": 66,
    "reasons": ["ratio_native", "duration_fits", "cheapest"]
  },
  "alternatives": [],
  "applied": { "duration_seconds": 5, "aspect_ratio": "9:16", "preference": "balanced" }
}
```

Reason codes: `ratio_native`, `duration_fits`, `references_supported`, `audio_supported`,
`cheapest`, `highest_quality`, `mock_provider`; the UI localizes them.

Endpoint: `POST /api/v1/shots/{shot_id}/model-recommendation`. Choosing “Auto” on the shot
page refreshes the recommendation as duration, ratio, references or preference change, and
estimate plus generation reuse the same `provider/model` so the model never switches
silently. `GET /providers/models` also exposes each model's `modes`, `max_duration`,
`ratios`, `max_references`, `supports_audio`, `credits_per_second` and `quality_tier`.

### 2.3 Model discovery

The catalogue has three sources:

1. **Static catalogue** for accurate labels, capabilities and cost baselines.
2. **CLI discovery**: at startup `pippit-tool-cli model` and `kling --quiet who_am_i`
   contribute the models those CLIs actually expose (including new ones); Pippit draft
   preview models are skipped for now.
3. **Model Studio discovery**: the OpenAI-compatible `/models` endpoint (191 models at the
   time of writing) adds the **image** models it exposes (for example
`wan2.7-image`, `wan2.7-image-pro`). `qwen-image-*` and `z-image-*` use other image APIs
and are not wired yet). That endpoint does **not** list video
models, so the video catalogue stays curated here. Results are cached for ten minutes and any
source failure falls back to the catalogue already available; `GET /providers/models` merges
all three so the UI picks up new models without code changes. Set
`VIDEOAGENT_CLI_MODEL_DISCOVERY_ENABLED=false` to disable CLI discovery.

### 2.4 Internal pricing

`credits_per_second` in the catalogue is the **internal** credit rate per second; both
`estimate` and the router's `estimated_credits` use it (Kling 4.0 costs 2 credits/second, so
a 5-second render estimates at 10; Seedance 2.5 is 1/second). Models missing from the
catalogue fall back to 1/second. Image generation stays at a flat 2 credits.

This is the user-facing quota, **not the vendor's invoice**: Pippit/Kling credits and
Model Studio pay-per-use pricing are not converted here, and estimation does not check the
vendor balance.

## 3. Mock provider

Used for offline development, unit tests and Playwright E2E; it never bills anyone.

- Config: `VIDEOAGENT_VIDEO_PROVIDER=mock`
- Behaviour: submit returns `mock-<uuid>`, polling succeeds immediately against a bundled sample.
- Limits: it does not reproduce real provider timeouts, quotas or error codes.

## 4. Pippit provider

The server owns the Pippit CLI session, so browsers only see VideoAgent sessions.

```env
VIDEOAGENT_VIDEO_PROVIDER=pippit
VIDEOAGENT_PIPPIT_CLI_COMMAND=pippit-tool-cli
VIDEOAGENT_PIPPIT_VIDEO_MODEL=
VIDEOAGENT_PIPPIT_VIDEO_RESOLUTION=
VIDEOAGENT_PIPPIT_TIMEOUT_SECONDS=180
VIDEOAGENT_PIPPIT_ACCESS_KEY=      # CI only; prefer the browser login
```

- Submit: `generate-video` with prompt, duration, ratio, model and multimodal references.
- Poll: `query-result --thread-id --run-id`; the task id is a JSON reference to both
  fields, so jobs survive restarts.
- Account: `GET /providers/pippit` for status, `GET /providers/pippit/credits` for balance.
- Errors: missing binary → `503`, not logged in → `409`, upstream failure → `502`.
- **CLI compatibility (1.0.57+)**: `query-result` requires `--download-dir` and
  `generate-video` requires an explicit `--resolution` (720p by default). Results prefer the
  CLI-downloaded `output_path` because `download_url` can return 403. The two-phase
  `Seedance_2.5_draft` preview flow is not wired yet, so that model is hidden.

## 5. Kling provider

Two backends selected by `VIDEOAGENT_KLING_BACKEND`:

```env
VIDEOAGENT_KLING_BACKEND=cli          # cli | mcp
VIDEOAGENT_KLING_CLI_COMMAND=kling
VIDEOAGENT_KLING_CLI_TIMEOUT_SECONDS=180
VIDEOAGENT_KLING_EXPECTED_USER_ID=    # pins the authorized China-region account
```

- `cli`: runs `@klingai/cli-cn`; best for developer machines and single-host deploys.
- `mcp`: connects to `https://klingai.com/mcp` with the current user's OAuth token,
  encrypted at rest by `provider_credentials` and never exposed to the browser.
- An unconnected account without fallback returns `409 KLING_NOT_CONNECTED`.
- `kling who_am_i` and `kling account` provide read-only identity and credit checks.

### 5.1 Connect MCP (OAuth)

The MCP backend uses the **current user's** encrypted token, not a shared server credential:

1. `GET /api/v1/providers/kling/connect` registers a client (or uses
   `VIDEOAGENT_KLING_OAUTH_CLIENT_ID`), creates PKCE material and a single-use
   `oauth_flows` row valid for ten minutes, then returns `authorization_url`.
2. Complete the Kling consent in the browser. `GET /api/v1/providers/kling/callback?code&state`
   validates the state and expiry, exchanges the code, encrypts the tokens into
   `provider_connections` and redirects 303 back to the frontend.
3. `GET /api/v1/providers/kling` reports connection state; `DELETE` disconnects.
4. The admin Runtime card exposes the same flow through “Connect Kling account”.

State is single-use; expired, replayed or mismatched requests return 400.

## 6. Wanx provider (Alibaba Cloud Model Studio / Tongyi Wanx)

Pure HTTP with asynchronous tasks: submit returns a `task_id`, polling returns `video_url`.

```env
VIDEOAGENT_VIDEO_PROVIDER=wanx
VIDEOAGENT_WANX_API_KEY=sk-...
VIDEOAGENT_WANX_BASE_URL=https://dashscope.aliyuncs.com
VIDEOAGENT_WANX_MODEL=wan2.6-t2v
VIDEOAGENT_WANX_TIMEOUT_SECONDS=300
```

- **Same region is mandatory**: key, endpoint and model must match; workspace domains look
  like `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com`.
- **Clamped parameters**: duration 2–15s; ratios 16:9, 9:16, 1:1, 4:3, 3:4 only, so a
  project's 21:9 falls back to 16:9.
- **Image-to-video**: public URLs pass through; local references are base64 data URIs, so
  very large images should go through OSS and a public URL instead.
- **Result URLs expire after 24 hours**: `materialize_generation_result` downloads and
  persists them immediately.
- **Model aliases**: `WANX_MODEL_ALIASES` maps labels such as `Wanx/Wan 2.6` to model ids.
- Unit tests use `httpx.MockTransport` and cover submission, status mapping, error codes
  and local image encoding.

Image models use two endpoints: `wan2.7-image` / `wan2.7-image-pro` call the synchronous
`/api/v1/services/aigc/multimodal-generation/generation`; `wanx2.1-t2i-turbo` uses the
asynchronous `/api/v1/services/aigc/text2image/image-synthesis`. Both support **text-to-image**
only today; pick a Kling image model for reference-image generation.

### 6.1 HappyWan provider (Alibaba Cloud Model Studio / all-in-one reference)

HappyWan shares Wanx's async task protocol but requires a **workspace-scoped** Model Studio
domain; `dashscope.aliyuncs.com` is not accepted. A single clip can be up to 45 seconds and
can use reference images, videos and audio. This integration currently covers text/image to
video with `reference_image`.

```env
VIDEOAGENT_VIDEO_PROVIDER=happywan
VIDEOAGENT_HAPPYWAN_API_KEY=sk-...
VIDEOAGENT_HAPPYWAN_WORKSPACE_ID=ws-...
VIDEOAGENT_HAPPYWAN_REGION=cn-hongkong
# Or override with a full domain:
# VIDEOAGENT_HAPPYWAN_BASE_URL=https://{WorkspaceId}.cn-hongkong.maas.aliyuncs.com
VIDEOAGENT_HAPPYWAN_MODEL=happywan
VIDEOAGENT_HAPPYWAN_RESOLUTION=720P
VIDEOAGENT_HAPPYWAN_TIMEOUT_SECONDS=300
```

- Model id is `happywan`; key, endpoint and model must be in the same region.
- Duration is clamped to 2–45s; requests use `reference_image` (not first frame) to preserve
  Chloe's identity.
- Result URLs expire after 24 hours and are persisted immediately by
  `materialize_generation_result`.
- Missing `WorkspaceId` fails fast instead of silently falling back to another model.
- Unit tests use `httpx.MockTransport` for the 45s payload, reference image and task status.

### 6.2 ComfyUI provider (self-hosted or remote)

ComfyUI is an **external renderer**, not a node editor embedded in VideoAgent. The backend
submits an allowlisted API-format workflow, polls `/history/{prompt_id}` and downloads the
result into VideoAgent storage. The browser never talks to ComfyUI.

```env
VIDEOAGENT_VIDEO_PROVIDER=comfyui
VIDEOAGENT_COMFYUI_BASE_URL=http://gpu-box:8188
VIDEOAGENT_COMFYUI_API_KEY=change-me
VIDEOAGENT_COMFYUI_API_KEY_HEADER=X-API-Key
VIDEOAGENT_COMFYUI_WORKFLOW_DIR=.data/comfyui-workflows
VIDEOAGENT_COMFYUI_WORKFLOW_REGISTRY=workflows.json
VIDEOAGENT_COMFYUI_MODEL=comfyui-video
VIDEOAGENT_COMFYUI_TIMEOUT_SECONDS=900
VIDEOAGENT_COMFYUI_DEFAULT_FPS=16
```

`VIDEOAGENT_COMFYUI_BASE_URL` is required. The model appears in `GET /providers/models`
only when the URL is configured. Keep ComfyUI behind a VPN, private network or an
authenticated reverse proxy; never expose port `8188` directly.

#### Workflow registry

Export the workflow from ComfyUI with **Save (API Format)** and keep it in the workflow
directory. `workflows.json` maps a model id to the file and the JSON paths that receive
VideoAgent parameters:

```json
{
  "comfyui-video": {
    "workflow": "text2video.json",
    "bindings": {
      "prompt": ["6", "inputs", "text"],
      "negative_prompt": ["7", "inputs", "text"],
      "width": ["5", "inputs", "width"],
      "height": ["5", "inputs", "height"],
      "frames": ["5", "inputs", "length"],
      "fps": ["5", "inputs", "fps"],
      "seed": ["3", "inputs", "seed"],
      "reference_image": ["10", "inputs", "image"]
    }
  }
}
```

Supported bindings are `prompt`, `negative_prompt`, `width`, `height`, `frames`, `fps`,
`seed`, `reference_image`, `duration_seconds`, `aspect_ratio` and `task_type`. Bindings are
applied by JSON path, never by string replacement. Reference images are uploaded through
`POST /upload/image`; the first reference is used.

#### Lifecycle

1. `POST /prompt` with the built workflow; store the returned `prompt_id`.
2. Poll `GET /history/{prompt_id}`; if it is absent, check `GET /queue` to distinguish
   running/queued from expired.
3. Find the first `.mp4` or `.webm` output and download it through `GET /view`.
4. Return a `file://` URL; `materialize_generation_result` copies it into media storage.
5. Map `execution_error` to `failed` and let the existing credit refund path run.

ComfyUI has no built-in multi-user auth or credit accounting. Run one queue per GPU,
restrict the reverse proxy to the VideoAgent backend, allowlist workflows, cap frames and
resolution, and pin the model/custom-node versions.

## 7. Planner and vision review (LLM provider)

Both are OpenAI-compatible: switch vendors with `base_url`, `api_key` and `model`.

```env
# DeepSeek (default)
VIDEOAGENT_LLM_BASE_URL=https://api.deepseek.com/v1
VIDEOAGENT_LLM_MODEL=deepseek-flash

# Qwen
VIDEOAGENT_LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VIDEOAGENT_LLM_MODEL=qwen-plus

# Vision review
VIDEOAGENT_VISION_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VIDEOAGENT_VISION_MODELS=["qwen-vl-max"]
```

- Without a key the deterministic local planner runs; nothing is called silently.
- A remote planner timeout or unparsable answer falls back locally and is reported in the
  agent trace.
- Visual review only runs on an exported film; with no evaluator configured the UI says so
  instead of inventing scores.

## 8. Media storage

```env
VIDEOAGENT_MEDIA_STORAGE=local        # local | oss
VIDEOAGENT_MEDIA_DIR=.data/media
VIDEOAGENT_OSS_ENDPOINT=
VIDEOAGENT_OSS_BUCKET=
VIDEOAGENT_OSS_ACCESS_KEY_ID=
VIDEOAGENT_OSS_ACCESS_KEY_SECRET=
VIDEOAGENT_OSS_PREFIX=videoagent
```

- `local`: the media directory is the durable copy; this is the default.
- `oss`: writes are mirrored (uploads, generated images, generated videos, exports,
  covers) and reads restore on a cache miss. FFmpeg always works on local files.
- Run `cd services/api && uv sync --extra oss` first; missing credentials raise a
  `StorageError` rather than silently degrading.

### 8.1 Create the bucket and a RAM user

**Do not use the root account AccessKey.** Production and team environments should use a
RAM user restricted to one bucket and prefix.

1. Enable OSS and create a bucket:
   - Same region as the API and Model Studio (for example `oss-cn-beijing`).
   - Access control: **private** — the app proxies downloads through its own API.
   - Static website hosting is not required.
2. Create a RAM user: RAM console → Users → Create User, tick "OpenAPI access", generate an
   AccessKey only (no console password).
3. Attach a custom least-privilege policy scoped to the prefix this repository uses:

```json
{
  "Version": "1",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["oss:PutObject", "oss:GetObject", "oss:DeleteObject"],
      "Resource": ["acs:oss:*:*:your-bucket/videoagent/*"]
    }
  ]
}
```

4. Fill group 4 in `.env` and run `cd services/api && uv sync --extra oss`.
5. Verify with `uv run --project services/api python scripts/check-oss.py`; it performs a
   put → get → delete round trip and prints the bucket and endpoint.

Notes: when ECS and the bucket share a region, the internal endpoint
(`https://oss-cn-beijing-internal.aliyuncs.com`) avoids public traffic; local development
must use the public endpoint. Only static AK/SK are supported today; STS is not wired yet.

## 9. Adding a provider

1. Implement `name / estimate / submit / status` under `providers/`.
2. Register the mode in `providers/factory.py` and, for per-user auth, in
   `services/provider_resolver.py`.
3. Add a `VIDEOAGENT_`-prefixed setting and an empty example in `.env.example`.
4. If model aliases are needed, extend the alias table and the `Provider/Model` regex in
   `api/generation.py`.
5. Write contract tests with MockTransport or a fake CLI; never require a paid call.

## 10. Known limits

- Live Wanx, Kling MCP and Pippit runs need real keys or sessions; CI only runs contract tests.
- The OSS backend is unit-tested against a fake SDK, not a live bucket in CI.
- Wanx cannot produce 21:9; crop at export time instead of relying on the provider.

References: [DashScope OpenAI-compatible API](https://www.alibabacloud.com/help/en/model-studio/qwen-api-via-openai-chat-completions),
[Wanx text-to-video API](https://help.aliyun.com/zh/model-studio/text-to-video-api-reference),
[OSS Python SDK](https://help.aliyun.com/zh/oss/developer-reference/python-sdk/)
