# VideoAgent 模型文档

| 属性 | 内容 |
| --- | --- |
| 文档版本 | v1.0 |
| 更新日期 | 2026-11-21 |
| 范围 | 视频生成 Provider、规划器与视觉评审、媒体存储、配置与排查 |

本文件是 Provider 相关内容的唯一入口：视频生成、LLM、视觉评审和媒体存储都在这里说明，
不再分散到各文档。

## 1. 总览

| Provider | 接入方式 | 能力 | 鉴权 | 配置前缀 |
| --- | --- | --- | --- | --- |
| `mock` | 进程内 | 文生视频、图生视频（本地样例素材） | 无 | — |
| `pippit` | CLI 子进程 | 文生/图生视频、任务查询、积分余额 | 服务端 CLI 登录 | `VIDEOAGENT_PIPPIT_*` |
| `kling` | CLI 或 MCP | 文生/图生视频、动作控制、多模态参考 | 国内版 CLI OAuth 或用户 MCP Token | `VIDEOAGENT_KLING_*` |
| `wanx` | HTTP（DashScope） | 文生/图生视频、多镜头叙事 | 服务端 API Key | `VIDEOAGENT_WANX_*` |
| `happywan` | HTTP（百炼业务空间） | 全能参考、文生/图生视频、单段最长 45 秒 | 服务端 API Key + Workspace 域名 | `VIDEOAGENT_HAPPYWAN_*` |

规划器与视觉评审走 OpenAI 兼容协议（DeepSeek、通义千问等），媒体存储有 `local` 与 `oss`
两种后端。所有凭据只来自环境变量或 `.env`，不进入代码和仓库。

## 2. 选择与解析顺序

1. `VIDEOAGENT_VIDEO_PROVIDER` 决定默认 Provider（`mock` / `pippit` / `kling` / `wanx` / `happywan`）。
2. 项目 Brief 中的 `Provider/模型` 标签（如 `Wanx/Wan 2.6`）优先于默认值。
3. 前端在估算或生成时显式提交的 `provider` 再次覆盖。
4. `mock` 模式直接返回 Mock Provider，不访问任何外部服务。
5. `auto` 模式下，Kling 未连接且允许降级时回退到 Mock，并如实告知用户。

### 2.1 模型目录与前端选择

模型不再写死在前端：`GET /api/v1/providers/models` 返回统一目录
（`provider` / `model` / `label` / `display` / `kind`），工作区的视频与图片选择器在挂载时拉取，
接口不可用时回退到打包时的目录。项目 Brief 里的 `Provider/Label` 标签也通过同一份目录解析。

运营可以在不改代码的情况下调整目录：

```env
# 追加模型（JSON 数组，kind 为 video 或 image）
VIDEOAGENT_EXTRA_MODELS=[{"provider":"wanx","model":"wan2.2-t2v-plus","label":"Wan 2.2 Plus"}]
# 隐藏默认模型（按 model id 或 "Provider/Label"）
VIDEOAGENT_DISABLED_MODELS=["kling-video-v2_5"]
```

静态落地页（GitHub Pages）没有 API，仍使用打包目录作为回退。

### 2.2 自动推荐（Auto）

创作框的 Auto 不在项目创建时决定模型；到镜头阶段由用户填写选项，服务端按选项推荐：

| 输入 | 说明 |
| --- | --- |
| `generation_mode` | 文生视频 / 图生视频 |
| `duration_seconds` | 1–30 秒 |
| `aspect_ratio` | 16:9 / 21:9 / 9:16 / 1:1 等 |
| `reference_image_count` | 参考图数量 |
| `audio_enabled` | 是否需要音频 |
| `preference` | `budget` / `balanced` / `quality` |

路由先按能力硬过滤（模式、时长上限、原生比例、参考图槽位、音频、Provider 是否可用），
再按偏好加权打分（预算、画质档位、参数贴合度），返回首选与候补：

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

理由码：`ratio_native`、`duration_fits`、`references_supported`、`audio_supported`、
`cheapest`、`highest_quality`、`mock_provider`；前端按当前语言渲染。

接口：`POST /api/v1/shots/{shot_id}/model-recommendation`。镜头页选择「自动推荐」后，
时长、比例、参考图或偏好变化会实时刷新推荐，估算与生成复用同一个 `provider/model`，
不会静默换模型。`GET /providers/models` 同时返回每个模型的 `modes`、`max_duration`、
`ratios`、`max_references`、`supports_audio`、`credits_per_second`、`quality_tier`。

### 2.3 模型发现

目录有三个来源：

1. **静态目录**：准确的标签、能力与价格基线；
2. **CLI 发现**：启动时运行 `pippit-tool-cli model` 和 `kling --quiet who_am_i`，
   把 CLI 实际开放的模型（含新模型）并入目录，Pippit 的 draft 样片模型暂不纳入；
3. **百炼发现**：调用 OpenAI 兼容 `/models`（当前返回 191 个模型）补充**图像模型**
（如 `wan2.7-image`、`wan2.7-image-pro`）。`qwen-image-*`、`z-image-*` 走其他图像
接口，暂未接入。该接口**不返回视频模型**，
视频目录仍由本文件维护。发现结果缓存 10 分钟，任一来源失败都静默回退到已有目录；`GET /providers/models`
合并三部分，前端无需改代码即可看到新模型。可用 `VIDEOAGENT_CLI_MODEL_DISCOVERY_ENABLED=false`
关闭 CLI 发现。

### 2.4 内部计价

目录里的 `credits_per_second` 是**内部积分**的分/秒单价：`estimate` 与自动推荐的
`estimated_credits` 都按它计算（例如 Kling 4.0 为 2 分/秒，5 秒估算 10 分；Seedance 2.5 为
1 分/秒）。未在目录中的模型回退为 1 分/秒。图片生成仍固定 2 分。

注意：这只是用户侧配额，**不是厂商实际计价**——Pippit/Kling 各自的积分与百炼的按量费用
都没有折算进这张表，估算也不校验厂商余额。

## 3. Mock Provider

用于离线开发、单元测试和 Playwright E2E，不产生费用。

- 配置：`VIDEOAGENT_VIDEO_PROVIDER=mock`
- 行为：提交返回 `mock-<uuid>`，轮询立即成功并指向仓库内置样例视频。
- 限制：不验证真实 Provider 的时限、配额和错误码。

## 4. Pippit Provider

服务端持有 Pippit CLI 的登录态，浏览器只拿到 VideoAgent 自己的会话。

```env
VIDEOAGENT_VIDEO_PROVIDER=pippit
VIDEOAGENT_PIPPIT_CLI_COMMAND=pippit-tool-cli
VIDEOAGENT_PIPPIT_VIDEO_MODEL=
VIDEOAGENT_PIPPIT_VIDEO_RESOLUTION=
VIDEOAGENT_PIPPIT_TIMEOUT_SECONDS=180
VIDEOAGENT_PIPPIT_ACCESS_KEY=      # 仅 CI 使用，优先浏览器登录
```

- 提交：`generate-video`，携带提示词、时长、比例、模型与多模态参考文件。
- 查询：`query-result --thread-id --run-id`，`task_id` 是这两个字段的 JSON 引用，可跨重启恢复。
- 账号：`GET /providers/pippit` 读状态，`GET /providers/pippit/credits` 读余额。
- 错误：CLI 缺失 → `503`；未登录 → `409`；上游失败 → `502`。
- **CLI 兼容（1.0.57+）**：`query-result` 必须带 `--download-dir`，`generate-video` 必须显式
  `--resolution`（默认补 720p）。结果优先使用 CLI 下载的 `output_path`（`download_url` 可能
  返回 403）。`Seedance_2.5_draft` 的两阶段样片流程尚未接入，目录暂不提供该模型。

## 5. Kling Provider

两种后端，由 `VIDEOAGENT_KLING_BACKEND` 选择：

```env
VIDEOAGENT_KLING_BACKEND=cli          # cli | mcp
VIDEOAGENT_KLING_CLI_COMMAND=kling
VIDEOAGENT_KLING_CLI_TIMEOUT_SECONDS=180
VIDEOAGENT_KLING_EXPECTED_USER_ID=    # 固定已授权的国内版账号
```

- `cli`：调用国内版 `@klingai/cli-cn`，适合开发机和单机部署。
- `mcp`：用当前用户的 OAuth Token 连接 `https://klingai.com/mcp`，Token 由
  `provider_credentials` 加密存储，不落浏览器。
- 未连接且不可降级时返回 `409 KLING_NOT_CONNECTED`。
- 可用 `kling who_am_i` 与 `kling account` 做只读核对。

### 5.1 连接 MCP（OAuth）

MCP 后端使用**当前用户**的加密 token，不是服务端共享凭据：

1. `GET /api/v1/providers/kling/connect`：动态注册客户端（或使用
   `VIDEOAGENT_KLING_OAUTH_CLIENT_ID`）、生成 PKCE、写入 10 分钟有效的一次性
   `oauth_flows`，返回 `authorization_url`。
2. 浏览器打开该地址完成可灵授权，回调 `GET /api/v1/providers/kling/callback?code&state`：
   校验 state/过期、交换 token、加密写入 `provider_connections`，然后 303 回到前端。
3. `GET /api/v1/providers/kling` 查看连接状态，`DELETE` 断开连接。
4. 管理后台 Runtime 卡片的「Connect Kling account」按钮已接同一流程。

state 一次性使用；过期、重放或 provider 不匹配都会返回 400。

## 6. Wanx Provider（阿里云百炼 / 通义万相）

纯 HTTP，异步任务：提交拿 `task_id`，轮询取 `video_url`。

```env
VIDEOAGENT_VIDEO_PROVIDER=wanx
VIDEOAGENT_WANX_API_KEY=sk-...
VIDEOAGENT_WANX_BASE_URL=https://dashscope.aliyuncs.com
VIDEOAGENT_WANX_MODEL=wan2.6-t2v
VIDEOAGENT_WANX_TIMEOUT_SECONDS=300
```

- **地域必须一致**：API Key、Endpoint、模型跨地域会失败；业务空间专属域名形如
  `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com`。
- **参数收敛**：时长夹到 2–15 秒；比例只接受 16:9 / 9:16 / 1:1 / 4:3 / 3:4，项目的 21:9
  回退为 16:9。
- **图生视频**：公网图片 URL 原样传递；本地参考图编码为 base64 data URI，超大图建议先传
  OSS 再传 URL。
- **结果 24 小时失效**：`materialize_generation_result` 立即下载并转存到媒体存储。
- **模型别名**：`WANX_MODEL_ALIASES` 把 `Wanx/Wan 2.6`、`Wanx/Wan 3.0 Prime` 等标签映射到
  模型 ID。
- 单测使用 `httpx.MockTransport`，覆盖提交、状态映射、错误码和本地图片编码。

图像模型分两套接口：`wan2.7-image` / `wan2.7-image-pro` 走同步的
`/api/v1/services/aigc/multimodal-generation/generation`；`wanx2.1-t2i-turbo` 走
`/api/v1/services/aigc/text2image/image-synthesis` 异步任务。两者目前都只支持**文生图**，
参考图生图请选择 Kling 图片模型。

### 6.1 HappyWan Provider（阿里云百炼 / 全能参考）

HappyWan 与 Wanx 共用异步任务协议，但必须使用**业务空间专属域名**，不能走
`dashscope.aliyuncs.com`。单段时长上限 45 秒，支持参考图、参考视频和参考音频；
本项目当前只接通文生/图生视频和 `reference_image`。

```env
VIDEOAGENT_VIDEO_PROVIDER=happywan
VIDEOAGENT_HAPPYWAN_API_KEY=sk-...
VIDEOAGENT_HAPPYWAN_WORKSPACE_ID=ws-...
VIDEOAGENT_HAPPYWAN_REGION=cn-hongkong
# 也可直接用完整域名覆盖：
# VIDEOAGENT_HAPPYWAN_BASE_URL=https://{WorkspaceId}.cn-hongkong.maas.aliyuncs.com
VIDEOAGENT_HAPPYWAN_MODEL=happywan
VIDEOAGENT_HAPPYWAN_RESOLUTION=720P
VIDEOAGENT_HAPPYWAN_TIMEOUT_SECONDS=300
```

- 模型名固定为 `happywan`；API Key、Endpoint、模型必须属于同一地域。
- 时长夹到 2–45 秒；生成请求使用 `reference_image`（不是首帧），适合保持 Chloe 身份。
- 结果 URL 24 小时失效，仍由 `materialize_generation_result` 立即转存。
- 没有 `WorkspaceId` 时 provider 启动即报配置错误，不会静默退回其他模型。
- 单测使用 `httpx.MockTransport` 覆盖 45 秒参数、参考图和任务状态。

### 6.2 ComfyUI Provider（本机或远程）

ComfyUI 是**外部渲染器**，不是嵌入 VideoAgent 的节点编辑器。后端提交白名单内的
API Format workflow，轮询 `/history/{prompt_id}`，再把结果下载到 VideoAgent 的存储。
浏览器不直接访问 ComfyUI。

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

必须配置 `VIDEOAGENT_COMFYUI_BASE_URL`；只有配置后，模型才会出现在
`GET /providers/models`。ComfyUI 应放在 VPN、内网或带认证的反向代理后面，不要直接暴露
`8188`。

#### Workflow registry

在 ComfyUI 中用 **Save (API Format)** 导出 workflow，放入 workflow 目录。
`workflows.json` 把模型 id 映射到文件及参数绑定的 JSON path：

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

支持的绑定：`prompt`、`negative_prompt`、`width`、`height`、`frames`、`fps`、`seed`、
`reference_image`、`duration_seconds`、`aspect_ratio`、`task_type`。绑定按 JSON path
写入，不做字符串替换。参考图通过 `POST /upload/image` 上传，使用第一张。

#### 生命周期

1. `POST /prompt` 提交 workflow，保存返回的 `prompt_id`；
2. 轮询 `GET /history/{prompt_id}`；若为空，再查 `GET /queue` 区分运行中、排队中或已过期；
3. 找到第一个 `.mp4` 或 `.webm` 输出，通过 `GET /view` 下载；
4. 返回 `file://` URL，由 `materialize_generation_result` 拷贝到媒体存储；
5. `execution_error` 映射为 `failed`，走现有退款流程。

ComfyUI 没有内建多用户认证和额度体系。每个 GPU 只跑一个队列，反向代理只允许
VideoAgent 后端访问，workflow 必须白名单，限制帧数和分辨率，并固定模型/custom node 版本。

## 7. 规划器与视觉评审（LLM Provider）

两者都是 OpenAI 兼容接口，改 `base_url` + `api_key` + `model` 即可切换厂商。

```env
# DeepSeek（默认）
VIDEOAGENT_LLM_BASE_URL=https://api.deepseek.com/v1
VIDEOAGENT_LLM_MODEL=deepseek-flash

# 通义千问
VIDEOAGENT_LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VIDEOAGENT_LLM_MODEL=qwen-plus

# 视觉评审
VIDEOAGENT_VISION_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VIDEOAGENT_VISION_MODELS=["qwen-vl-max"]
```

- 不配置 Key 时使用确定性的本地 Planner，不会静默调用外部模型。
- 远程 Planner 超时或返回不可解析结果时，回退本地 Planner 并在 Agent 轨迹中说明。
- 视觉评审只对已导出的成片运行；未配置评估器时明确提示，不伪造分数。

## 8. 媒体存储

```env
VIDEOAGENT_MEDIA_STORAGE=local        # local | oss
VIDEOAGENT_MEDIA_DIR=.data/media
VIDEOAGENT_OSS_ENDPOINT=
VIDEOAGENT_OSS_BUCKET=
VIDEOAGENT_OSS_ACCESS_KEY_ID=
VIDEOAGENT_OSS_ACCESS_KEY_SECRET=
VIDEOAGENT_OSS_PREFIX=videoagent
```

- `local`：媒体目录即持久层，默认行为。
- `oss`：写入时镜像（上传、生成图、生成视频、成片、封面），读取缺失时回源；FFmpeg 始终
  处理本地文件。
- 启用前先 `cd services/api && uv sync --extra oss`；缺凭据抛 `StorageError`，不静默降级。

### 8.1 创建 Bucket 与 RAM 子账号

**不要用主账号 AccessKey。** 生产与团队环境用 RAM 子账号，权限限定到 Bucket + 前缀。

1. 开通 OSS，创建 Bucket：
   - 地域与 API/百炼一致（例如北京 `oss-cn-beijing`）。
   - 读写权限选**私有**——应用通过自己的 API 代理下载，不需要公共读。
   - 不需要开启静态网站托管。
2. 创建 RAM 用户：控制台 → RAM 访问控制 → 用户 → 创建用户，勾选「OpenAPI 调用访问」，
   只生成 AccessKey，不创建控制台登录密码。
3. 给该用户绑定自定义策略（最小权限，只覆盖本仓库使用的前缀）：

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

4. 填 `.env` 第 4 组，执行 `cd services/api && uv sync --extra oss`。
5. 验证：`uv run --project services/api python scripts/check-oss.py` 会做一次
   put → get → delete 往返，并打印 Bucket 与 Endpoint。

补充：ECS 与 Bucket 同地域时可用内网 Endpoint
（`https://oss-cn-beijing-internal.aliyuncs.com`）省流量；本地开发必须用公网 Endpoint。
当前只支持静态 AK/SK，尚未接入 STS 临时凭证。

## 9. 新增一个 Provider

1. 在 `providers/` 实现 `name / estimate / submit / status` 四个成员。
2. 在 `providers/factory.py` 注册模式，必要时在 `services/provider_resolver.py` 处理用户级鉴权。
3. 在 `config.py` 用 `VIDEOAGENT_` 前缀增加配置，并在 `.env.example` 留空示例。
4. 如果支持模型别名，加入 `api/generation.py` 的别名表与 `Provider/模型` 正则。
5. 用 MockTransport 或 Fake CLI 写契约测试，不依赖真实付费调用。

## 10. 已知限制

- Wanx、Kling MCP、Pippit 的真实联调需要各自的 Key 或登录态，CI 只跑契约测试。
- OSS 后端仅对假 SDK 做过单测，未在 CI 上跑真实 Bucket。
- 万相不支持 21:9；需要 21:9 时请在导出阶段裁切，而不是依赖 Provider。

参考：[DashScope OpenAI 兼容接口](https://www.alibabacloud.com/help/zh/model-studio/qwen-api-via-openai-chat-completions)、
[万相文生视频 API](https://help.aliyun.com/zh/model-studio/text-to-video-api-reference)、
[OSS Python SDK](https://help.aliyun.com/zh/oss/developer-reference/python-sdk/)
