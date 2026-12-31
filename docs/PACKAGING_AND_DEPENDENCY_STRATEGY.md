# 打包策略与外部依赖安装策略（Windows）

> 适用范围：`dsh-pet-voice-chat`（显示名「实时语音桌宠」）Windows 10/11 x64 单平台发行。
> 配套阅读：`docs/ONEDIR_PACKAGING.md`（现有 onedir 构建细节与产物门禁）、`LOCAL-ASR-安装指引.md`、`GPT-SOVITS-安装指引.md`。
> 本文是**决策与执行方案**：先给现状盘点，再给两条策略（打包 / 外部依赖），最后给分期任务与待确认决策。

---

## 0. 目标与硬约束

1. **安装即可用**：装完核心安装包，不装 Python、不装任何运行库、不需要管理员权限，就能启动桌宠、聊天、识屏、云语音（填 Key）。
2. **重资产外置**：模型、语音运行时、GPT-SoVITS、角色包、插件都不进安装包，全部按需下载；每个下载物都有**清单、大小、SHA-256、镜像回退、断点续传、原子安装、可卸载**。
3. **失败可退**：任何外部组件下载/安装失败，核心功能不受影响，并能一键切到云端方案（豆包云 ASR/TTS）继续用。
4. **单一发行物**：正式发行只出 **1 个安装器 + 1 个便携 zip**，不再让用户面对 4 个变体。
5. **可复现**：发布产物只能由干净 CI 环境构建（本机开发环境装了 ML 全家桶，不可作为发行构建机）。

---

## 0.1 决策记录与外部借鉴（2026-12-27 定稿）

**决策（用户确认「D1–D5 全部采纳」）：**

| # | 决策点 | 结论 |
|---|---|---|
| D1 | 正式发行收口为单变体（`release` = 原 webm-chat，名称 `dsh-pet-voice-chat`），gif / no-chat 退出正式发行 | 采纳：`build_onedir.ps1` 新增 `release` 变体并设为默认，CI 只构建它 |
| D2 | 本地语音运行时包立项（先 whisper CPU，后 Qwen3 GPU） | 采纳：列入 P1/P2（本文 §3.3） |
| D3 | 签名方案 | 采纳：P0 留可跳过占位（`scripts/sign_windows.ps1`，无证书产出未签名包），有证书即接入（P3） |
| D4 | 组件资产托管：GitHub Releases（分卷 < 2 GiB）+ hf-mirror + ghproxy | 采纳：先用现有线路，国内体验差再补对象存储 |
| D5 | 自动更新默认开关 | 采纳：保持默认关，P3 再评估 |

**2026-12-27 追加决策（本机实机验证发现）：角色帧序列（frameseq）不随安装包。**
- 实情：帧序列是 106 段 webm 逐帧解码成的无损 WebP（24fps，~2 万帧，lossless v6 `exact=True`），
  体积 1.42 GiB（源 webm 仅 54 MB，膨胀 27.3×）；随包会让 release 产物达到 1.94 GiB。
- 决策：帧序列属于**可按需下载的角色动画素材包**（设置页 `pet/character_packs_page.py` 读
  `packs-index.json` 的 core/extra1..3 分件下载，已上线机制），不进安装包；安装包只带
  源 webm 视频（~54 MB）作为未安装素材包时的回退播放。
- 落地：`scripts/build_onedir.ps1` 暂存 `assets\characters` 时用 `robocopy /XD frameseq` 排除
  （暂存树 `build\bundle-assets\characters`，放在 `build\` 而非 `build-onedir\`——PyInstaller
  `--clean` 会清空 workpath）；构建不再调用 `check_frameseq_bundle.py` 硬门（脚本保留给
  打角色包时校验素材源）；`.github/workflows/build-windows.yml` 去掉 frameseq 预转换/缓存步骤；
  `scripts/audit_dist.py::MAX_BUNDLE_BYTES` 350 MiB → **700 MiB**（不含帧序列的基础产物实测
  ~524 MiB：ffmpeg 101M、cv2 86M、PySide6 70M、OCR+记忆模型 54M、onnxruntime 45M、webm 52M…）。

**借鉴 `D:\AI-video` 仓库打包策略的落点（已吸收进 P0）：**

1. **冻结进程内自检**：`<exe> --self-check [--self-check-out report.json]`（`packaging/frozen_selfcheck.py`）在冻结进程内 import 关键模块、查随包资源与 ffmpeg，输出 JSON 报告；入口在 `import pet.app` 之前分流。安装器冒烟（`verify_installer.ps1`）与 CI 都调用它。
2. **门禁 JSON 报告**：沿用 `scripts/release_gate.py --report <path>`，CI 在构建后再跑一次独立门禁（清单审核 + 运行时门禁 + `--smoke`）。
3. **构建依赖锁定**：新增 `requirements-build.txt`（`pyinstaller==6.22.3`），与 `requirements.txt` 分离；CI 固定 Python 3.12（与项目 `.venv` 一致）。
4. **版本资源生成**：`scripts/gen_version_info.py` 从 `pet/__init__.py` 单一来源生成 PyInstaller `--version-file`（`FileVersion` / `ProductVersion` / 中文产品名 / 公司名），不再手工维护模板。
5. **发布编排单一入口**：`scripts/build_release.ps1` 串起「构建 → 签名 → portable zip → 安装器 → 签名 → 安装器冒烟 → 清单生成/校验」，CI 工作流只负责环境、复核门禁与发布边界。
6. **签名在算哈希之前**：签 exe → 打 portable zip → 编安装器 → 签安装器 → 冒烟 → 再生成 `update.json` / `SHA256SUMS.txt`。

**与 AI-video 的差异（刻意不做）：** 暂不把 PyInstaller 参数迁成 `.spec`（沿用 `build_onedir.ps1` + `--paths packaging`，减少一次构建回归面）；VC++ runtime 统一到 System32 的产物改写留待后续按需评估。

**2026-12-28 实施结果（P0 已闭环并发布）：**
- `v0.1.0`（2026-12-27，tag 指向 `d4a1bac`）首次通过 `build-windows.yml` 发布：`dsh-pet-voice-chat-setup.exe`（227.8 MB）、`dsh-pet-voice-chat-portable.zip`（275.6 MB）、`SHA256SUMS.txt`、`update.json`；CI 把 `update.json` 提交回 `master`。
- `v0.1.1`（2026-12-28，tag 指向 `8c086d1`）发布修复版：`7fb4ef3` 语音对话域启用时连同硬依赖 `chat` 一起启用（向导同样展开 `required_closure`）；`5e4f71b` 非 ASCII API Key 可读提示（`providers.invalid_api_key_message`，不再误报「API 地址无效」）；`c71e1d7` 语音服务构建期 Key 校验（`resolve_llm_provider` 抛 `VoiceChatUnavailable`）。
- 发布期间顺带修复：仓库默认分支是 `master`（CI 触发与 `update.json` / `packs-index.json` 的 jsDelivr 地址由 `@main` 改 `@master`，`04508b3`）；`requirements.txt` 钉 `tokenizers<1`（1.0 移除 `Tokenizer.encode` 导致语义记忆静默降级 BM25，`d4a1bac`）；CI 首批失败修复（Windows 控制台 UTF-8、`tmp_path` 短路径、`resources/** -text` 的 `.gitattributes`、时区、气泡页码换行、设置标题行高度、chime 测试去 keyring 依赖，`1ee359b`–`bed208f`）。
- 2026-12-30 实机验证：干净环境安装 v0.1.0 后 `--self-check` 通过；目录导入（`D:\GPT-SoVITS-v5` 整合包 + `%LOCALAPPDATA%\dsh-pet-voice-chat\models\qwen3-asr-0.6b`）实测可用（GPT-SoVITS 服务 34s 就绪、合成 426 KB WAV；Qwen3-ASR 27.7s 就绪、转写 1.6s）；私有直播插件 `dsh-pet-live` 1.0.1 经宿主安装/启用/离线激活后正常运行（平台 `off` 时不联网）。

---

## 1. 现状盘点

### 1.1 已经具备

| 能力 | 位置 | 说明 |
|---|---|---|
| onedir 构建 + 瘦身 + 便携 zip | `scripts/build_onedir.ps1` | 5 变体（`release` 默认 + webm-chat/webm/gif-chat/gif 内部）；PyInstaller 排除 ML 运行时；`slim_bundle.py`、`check_bundle_encoding.py`、`verify_rapidocr_models.py`、`verify_bundle_runtime.py`、`audit_dist.py` |
| 启动冒烟 | `build_onedir.ps1` 末尾 | 主窗出现轮询 + `--settings` 分流 + `settings.lock` 校验 |
| Inno Setup 安装器 | `packaging/dsh-pet-voice-chat.iss` | 每用户安装（`PrivilegesRequired=lowest`）、`CloseApplications=yes`、卸载三步（`--stop` → `--uninstall-cleanup` → `--uninstall-data`） |
| 更新器 | `pet/updater.py` | `update.json`（jsDelivr 多源 + GitHub API）、安装包大小/SHA-256 校验、可信主机白名单、回滚；资产名优先 `dsh-pet-voice-chat-setup.exe`，旧名 `dsh-pet-voice-chat-webm-chat-setup.exe` 回退 |
| 语音组件下载框架 | `pet/voice_components.py` + `pet/voice_component_ui.py` + `pet/voice_component_consent.py` | 组件模型、许可确认弹窗、后台作业、`.part` 续传、大小校验、磁盘预检、原子替换、bsdtar 解压 |
| 角色素材包索引 | `packs-index.json` | GitHub Releases `assets-v1` 分卷（每卷 < 2 GiB）+ ghproxy 镜像 + sha256 |
| 版本唯一来源 | `pet/__init__.py::__version__` | 目前 `0.1.1`；`.iss` 默认版本同步 `0.1.1`（`audit_dist` 校验一致，CI 另以 `/DMyAppVersion` 注入） |

### 1.2 关键缺口（策略制定时）与当前状态

> **P0 已完成 1–4**（CI 工作流、发行编排、构建锁、变体名收口，见 §0.1 与 §4）；5–9 仍为后续工作（P1–P3），其中 5 在安装版可先通过「手填已有服务目录」绕过（2026-12-30 实测目录导入可用）。

1. **（已在 P0 解决）没有 CI 工作流**：当时仓库没有 `.github/workflows/`，`tests/test_ci_workflows.py` 写死了「三端 + pr-test」四份工作流；现已有 `pr-test.yml` / `build-windows.yml`，契约测试已重写为 Windows 单端。
2. **（已在 P0 解决）没有发行编排**：当时 `build_onedir.ps1` 到 `.iss` 之间是断的；现由 `scripts/build_release.ps1` 串起构建 → 签名占位 → portable zip → 安装器 → 安装器冒烟 → 清单生成/校验。
3. **（已在 P0 解决）没有构建锁**：当时 `requirements.txt` 没锁 PyInstaller 版本；现 `requirements-build.txt` 钉 `pyinstaller==6.22.3`，CI 钉 Python 3.12。
4. **（已在 P0 解决）变体名 = 数据目录名**：当时正式安装包名为 `dsh-pet-voice-chat-webm-chat`、数据落在带后缀目录；现 release 变体统一用正式名 `dsh-pet-voice-chat`，`pet/config.py` 迁移链已补旧变体目录。
5. **本地语音在安装版里基本不可用**（最大缺口）：
   - 冻结包排除了 `faster_whisper` / `ctranslate2` / `torch` / `transformers` / `qwen_asr`；
   - `qwen_runtime_available()` 在冻结环境恒为 False，`install_component("asr-qwen3")` 直接抛 `runtime_missing`；
   - `LocalAsrServiceManager._build_command()` 在冻结包里启动的是 `sys.executable --local-asr-service`，该进程 import `faster_whisper` 必然失败；
   - 目前唯一出路是用户在设置里手填「本地服务目录」（一个自带 `runtime/python.exe` 的外部目录），对普通用户不可达。（安装版实测：手填已有 GPT-SoVITS 目录与 Qwen3 模型目录可正常识别并运行；一键运行时包仍待 P1。）
6. **模型只校验大小、不校验 SHA-256**：`WHISPER_FILES` / `QWEN3_FILES` 只有 `(name, size)`；下载损坏或镜像投毒只能靠大小兜底。
7. **组件索引分散**：模型定义硬编码在 `pet/voice_components.py`，GPT-SoVITS URL 也硬编码，角色包在 `packs-index.json`，插件在插件更新索引——没有统一的「外部组件清单」。
8. **签名缺失**：exe 与安装器均未签名，SmartScreen 会拦。
9. **下载地址镜像只覆盖模型/GPT-SoVITS**；运行时包（新增）需要分卷托管方案（GitHub Release 单资产上限 2 GiB）。

---

## 2. 打包策略

### 2.1 发行物定义（只出两件）

| 产物 | 命名 | 形态 | 说明 |
|---|---|---|---|
| 安装器（主） | `dsh-pet-voice-chat-setup.exe` | Inno Setup 6，onedir 整目录 | 每用户安装到 `%LOCALAPPDATA%\Programs\dsh-pet-voice-chat`，开始菜单 + 可选桌面图标，自带卸载 |
| 便携包（辅） | `dsh-pet-voice-chat-portable.zip` | 同 onedir 目录 zip | 解压即用，数据仍在 `%APPDATA%` / `%LOCALAPPDATA%`（不写程序目录） |

**变体收口**：
- 正式发行 = 原 `webm-chat` 能力集，但**构建名统一为 `dsh-pet-voice-chat`**（不再带 `-webm-chat` 后缀），这样 exe 名、数据目录 `%APPDATA%\dsh-pet-voice-chat`、自启值名、日志名、安装器名全部与正式名一致。
- `gif-chat` / `webm` / `gif` 三个变体**不进正式发行**：脚本保留（内部调试/无聊天构建用），CI 不构建、不发布。
- 落地方式：`build_onedir.ps1` 的 `$variants` 增加 `release`（`Name='dsh-pet-voice-chat'`、`Entry='packaging\pet_entry.py'`）并设为默认；`.iss` 默认 `MyAppShortName/MyAppExeName/MyAppDir` 改为无后缀名；`pet/updater.py::select_windows_installer` 改为找 `dsh-pet-voice-chat-setup.exe`，**保留旧名回退**（老版本客户端还能发现新版本，但新版本不再产出旧名资产，因此需要发一版过渡或接受旧客户端需手动下载）；`pet/config.py` 迁移链补 `dsh-pet-voice-chat-webm-chat`（以及 `dsh-pet-standalone-webm-chat`）→ `dsh-pet-voice-chat`。

### 2.2 数据与安装布局

| 位置 | 内容 | 谁清理 |
|---|---|---|
| `%LOCALAPPDATA%\Programs\dsh-pet-voice-chat\` | 程序本体（exe + `_internal`） | 卸载删除（覆盖升级先清 `_internal`） |
| `%APPDATA%\dsh-pet-voice-chat\` | `config.json`、会话、`memory.db`、日志 | 卸载时询问是否保留 |
| `%LOCALAPPDATA%\dsh-pet-voice-chat\` | 模型 `models/`、GPT-SoVITS `packs/`、语音运行时 `runtimes/`、插件 `plugins/`、缓存 `cache/` | 卸载时询问是否保留（按组件列出大小） |
| `%TEMP%` | 解压 staging、更新安装包缓存 | 启动时清理遗留 staging；更新成功后清理 |

原则：**程序目录只读**（便携包也一样），所有可写数据都在用户目录；覆盖安装不动用户数据；卸载默认保留数据、显式询问后才删。

### 2.3 构建流水线（GitHub Actions，单平台）

新增 `.github/workflows/build-windows.yml`（`windows-latest`），单 job 串行，**唯一构建入口是 `scripts/build_release.ps1`**（工作流不复制构建命令）：

1. `actions/checkout`（手动 dispatch 可用 `source_ref`）+ `setup-python`（**钉死 3.12.x**，与项目 `.venv` 一致）+ `setup-node`（22，桥接冒烟）
2. `pip install -r requirements.txt -r requirements-build.txt`（运行时依赖与构建期工具分离）
3. `scripts/gen_update_manifest.py --check-tag "${{ github.ref_name }}"`（仅 tag ref：发布 tag 必须等于 `v<version>`）
4. 安装 Inno Setup（runner 未预装时 `choco install innosetup`）
5. `scripts/build_release.ps1`：`build_onedir.ps1 -Variant release`（暂存素材排除 frameseq；内部已含全部产物门禁与启动冒烟）→ 签 exe → 打 portable zip → `ISCC /DMyAppVersion=<version>` → 签安装器 → `scripts/verify_installer.ps1`（静默安装 → `--self-check` → 静默卸载保留数据）→ `gen_update_manifest.py --write` + `--check`（同时写 `SHA256SUMS.txt`）
6. 独立复核门禁：`python scripts/release_gate.py --app-dir dist-onedir/dsh-pet-voice-chat --smoke --report dist-onedir/release-gate.json`
7. 上传 artifact（tag 推送始终上传；手动 dispatch 需显式 `upload_artifact=true`）；**仅 `v*` tag 推送时**用 `softprops/action-gh-release` 创建 GitHub Release 并上传 `dsh-pet-voice-chat-setup.exe`、`dsh-pet-voice-chat-portable.zip`、`SHA256SUMS.txt`、`update.json`，随后把 `update.json` 提交回 `master`（更新器从 jsDelivr `@master/update.json` 拉取清单）

> 帧序列（frameseq）不随包，构建流程**没有**素材预转换/缓存步骤（`prepare_frameseq_bundle.py` / `check_frameseq_bundle.py` 仅用于打角色动画包）。

触发：
- `push: tags: ['v*']` → 全量构建 + 发布 Release + 提交清单；
- `workflow_dispatch`（`source_ref` / `upload_artifact` 默认 false）→ 全量构建 dry-run，不发布；
- PR 门禁另见 `.github/workflows/pr-test.yml`（Windows 单平台：`ruff check .` + 桥接冒烟 + `scripts/ci_shards.py` 四片 + webm 生命周期 4 个文件；不构建、不上传、不发布）。

配套改动：
- **已重写 `tests/test_ci_workflows.py`**：Windows 单端语义断言（PR 不发布/不上传、tag 才发布、签名/清单/安装器冒烟都在构建之后、上传与发布 `if:` 条件按事件真值表求值、`build_release.ps1` 阶段顺序、`.iss` 默认值），外加 `tests/test_release_pipeline.py` 覆盖 `gen_version_info` / `gen_update_manifest` / `frozen_selfcheck` / 冻结入口。
- 构建环境纪律：CI runner 是干净的（无 torch/pandas 等），`build_onedir.ps1` 里的排除清单继续保留作为兜底，不再作为主防线。

### 2.4 版本与更新清单（单一来源）

- 版本号唯一来源：`pet/__init__.py::__version__`，SemVer `X.Y.Z`。升版本时须同步 `packaging/dsh-pet-voice-chat.iss` 的 `#define MyAppVersion` 默认值（`scripts/audit_dist.py` 的 `version.consistency` 门要求两处一致；`tests/test_release_pipeline.py` 在 PR 阶段挡漂移），安装器实际版本仍以 `build_release.ps1` 的 `/DMyAppVersion` 注入为准。
- 发布 tag 必须为 `vX.Y.Z` 且与 `__version__` 相等（CI 首步校验，不等直接红）。
- 版本注入三处：`.iss` 的 `/DMyAppVersion=<ver>`；PyInstaller `--version-file`（由 `scripts/gen_version_info.py` 生成 `build/version_info.txt`——不能放 `build-onedir/`，PyInstaller `--clean` 会清空 workpath——写入 `FileVersion` / `ProductVersion` / 中文产品名 / 公司名）；`update.json` 的 `version`。
- `scripts/gen_update_manifest.py`（已实现）：
  - 输入：`pet/__init__.py` 版本、tag、Release 资产（`dist-onedir/` 下的 `dsh-pet-voice-chat-setup.exe` 与 `dsh-pet-voice-chat-portable.zip` 的名称/大小/sha256）、release notes 文件（`--notes-file`）；
  - 输出：`update.json`，结构沿用现有 updater 协议：
    ```json
    {
      "version": "0.1.1",
      "html_url": "https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/tag/v0.1.1",
      "notes": "...",
      "assets": {
        "dsh-pet-voice-chat-setup.exe": {
          "fileName": "dsh-pet-voice-chat-setup.exe",
          "urls": ["https://github.com/.../releases/download/v0.1.1/dsh-pet-voice-chat-setup.exe", "https://gh-proxy.com/...", "..."],
          "size": 123456789,
          "sha256": "...",
          "platform": "windows",
          "kind": "installer",
          "variant": "release"
        }
      }
    }
    ```
  - `--write` 同时把 `SHA256SUMS.txt`（`<sha256>  <name>`，`sha256sum -c` 兼容）写进 `dist-onedir/`；
  - `--check` 校验 `update.json` 与本次产物一致（版本、sha256、size、`SHA256SUMS.txt`），发布流水线里必过；
  - `--check-tag` 校验 tag 与版本一致（`vX.Y.Z` 形式必须等于 `v<version>`，分支名忽略）；
  - 提交策略（已实现）：tag 推送时 Release 同时上传 `update.json` 资产并由 CI 把 `update.json` 提交回 `master`（更新器目前从 jsDelivr `@master/update.json` 拉取；仓库默认分支是 master）。
- 自动更新默认策略保持不变（默认关闭、仅空闲且语音服务未运行时执行、保留上一版回滚），P0 不改行为。

### 2.5 代码签名

- 目标：`dsh-pet-voice-chat.exe` 与 `dsh-pet-voice-chat-setup.exe` 均带 Authenticode 签名 + 时间戳。
- 顺序（已落在 `scripts/build_release.ps1`）：PyInstaller 构建完成 → 签主 exe → 打 portable zip → ISCC 打包 → 签安装器 → 安装器冒烟 → 生成清单（`update.json` / `SHA256SUMS.txt` 在签名之后计算）。
- 证书通道：优先 Azure Trusted Signing（CI 友好、按量计费）；或 OV 代码签名证书 + 云 HSM。CI 里用 secrets（`DSH_SIGN_PFX_BASE64` / `DSH_SIGN_PFX_PASSWORD` / `DSH_SIGN_TIMESTAMP_URL`）注入，缺失时 `scripts/sign_windows.ps1` 打印跳过并 exit 0，不阻塞 P0。
- 未签名阶段的过渡：README/下载页明确提示「SmartScreen 可能提示未知发布者，点『更多信息 → 仍要运行』」；Release notes 附 `SHA256SUMS.txt` 供手工核对。

### 2.6 发布门禁矩阵（全绿才允许发布）

| # | 门禁 | 命令 | 阶段 |
|---|---|---|---|
| 1 | 静态检查 | `ruff check .` | PR + Release |
| 2 | 单测（核心/语音/设置/打包契约分片） | `pytest -m ...`（按 `scripts/ci_shards.py`） | PR + Release |
| 3 | 构建环境检查 | `python scripts/verify_bundle_runtime.py --environment` | 构建前 |
| 4 | 产物模块/资源/ML 禁入/合规 | `python scripts/verify_bundle_runtime.py --app-dir <dir>` | 构建后 |
| 5 | 产物清单审计（大小上限 700 MiB、版本一致、许可文件） | `python scripts/audit_dist.py --app-dir <dir>` | 构建后 |
| 6 | OCR 模型与引擎模块 | `python scripts/verify_rapidocr_models.py --app-dir <dir>` | 构建后 |
| 7 | 启动/停止冒烟 | `python scripts/release_gate.py --app-dir <dir> --smoke` | 构建后 |
| 8 | 安装器安装/卸载冒烟 | `scripts/verify_installer.ps1` | 打包后 |
| 9 | 清单一致性 | `python scripts/gen_update_manifest.py --check` | 发布前 |
| 10 | 签名校验（有证书时） | `signtool verify /pa /all` | 签名后 |

---

## 3. 外部依赖安装策略

### 3.1 分层模型

| 层 | 内容 | 获取方式 | 体积量级 | 默认 |
|---|---|---|---|---|
| **L0 随包** | CPython 运行时、PySide6、rapidocr + ONNX 模型（30 MB）、记忆向量模型 bge-small-zh（30 MB）、角色源 webm 视频（~54 MB，帧序列不随包）、ffmpeg（imageio-ffmpeg）、桥接插件、keyring/aiohttp/certifi/tzdata/psutil 等 | 安装包内 | 产物 ≤ 700 MiB | 必装 |
| **L1 云服务** | 豆包云 ASR/TTS（同一把语音 Key）、LLM 提供商 API Key | 用户填 Key（keyring 存储） | 0 | 无 GPU / 低配默认推荐 |
| **L2 语音组件** | ① faster-whisper 模型（1.6 GB）② **whisper 运行时包**（新增）③ Qwen3-ASR 模型（1.9 GB）④ **Qwen3 运行时包**（新增）⑤ GPT-SoVITS v5 整合包（10.6 GB，自带运行时） | 应用内按需下载（首次向导 / 设置页状态卡） | 0.3–11 GB | 仅用户确认后下载 |
| **L3 素材包** | 角色帧序列动画包（`packs-index.json` 的 core/extra1..3 分件，设置页下载；安装包只带源 webm 回退） | 应用内素材页下载 | core 144 MB，extra 各 256–266 MB（合计 ~0.9 GB） | 可选 |
| **L4 插件** | 私有直播插件 `dsh-pet-live` 等签名插件包 | 设置 → 插件，Ed25519 验签 | 小 | 可选 |

**红线**：L2/L3/L4 的任何下载都不得阻塞启动；未安装时对应功能显示「未安装 · 约 X GB」+「下载并安装」，并给出云端替代路径。

### 3.2 统一组件清单（Component Index）

新增 `components-index.json`（schema 1），作为 L2/L3 的唯一事实来源；仓库内保留一份随包快照（离线兜底），运行时优先拉取远端（jsDelivr / GitHub raw 多源），失败回退随包快照。

```json
{
  "schema": 1,
  "updated_at": "2026-12-27T00:00:00Z",
  "components": [
    {
      "id": "asr-runtime-whisper",
      "kind": "runtime",            // runtime | model | tts | pack
      "version": "1.0.0",
      "platform": "win32-x64",
      "min_app_version": "0.2.0",
      "title": "本地语音识别运行时（faster-whisper，约 0.5 GB）",
      "license": "MIT / BSD-3-Clause",
      "download_bytes": 480000000,
      "unpacked_bytes": 1200000000,
      "install_dir": "runtimes/asr-runtime-whisper",
      "requires": [],
      "parts": [
        {
          "name": "asr-runtime-whisper-1.0.0.zip",
          "size": 480000000,
          "sha256": "…",
          "urls": ["https://github.com/.../releases/download/components-v1/…", "https://gh-proxy.com/…"]
        }
      ]
    }
  ]
}
```

规则：
- **身份靠 sha256，不靠镜像**：URL 列表只是线路，任一镜像返回的内容都要过 `size + sha256`，不过就换下一条（沿用 updater 的「镜像不可信」口径）。
- **单卷 < 2 GiB**：GitHub Release 单资产上限 2 GiB；超过的组件（Qwen3 运行时、GPT-SoVITS 已由上游提供单文件 10.6 GB 走 HF）必须分卷。分卷名带序号，安装时按卷校验后合并解压。
- **主机白名单**：下载走 `pet/updater.py::_TRUSTED_ASSET_HOSTS` 同款白名单 + 逐跳重定向校验（`trusted_urlopen`）；新增 `hf-mirror.com` / `huggingface.co`（仅模型与 GPT-SoVITS 使用）。
- **`min_app_version`**：老版本客户端看到不兼容组件时不展示安装按钮，避免装完跑不起来。
- **`install_dir` 固定相对路径**（相对 `%LOCALAPPDATA%\dsh-pet-voice-chat`），不允许清单写绝对路径（防清单被篡改写任意目录）。
- **`requires`**：如 `asr-qwen3-model` 依赖 `asr-runtime-qwen3`；安装器按拓扑顺序安装，缺依赖时提示先装依赖。

### 3.3 补齐本地语音运行时包（核心新增）

**问题**：冻结包不能带 ML 运行时（体积、许可证、CUDA 版本、构建机污染），但用户没有 Python 也无法 `pip install`。

**方案：可移植运行时包（Portable Runtime Pack）**
- 形态：Windows 官方 embeddable CPython 3.12 + 预装 wheel（`--target site-packages`）+ 语音工作进程入口脚本，打成 zip 分卷，由应用下载安装到 `%LOCALAPPDATA%\dsh-pet-voice-chat\runtimes\<id>\<version>\`。
- 包内结构：
  ```
  runtimes/asr-runtime-whisper/1.0.0/
    python/python.exe           # embeddable CPython
    python/python312._pth       # 指向 site-packages
    site-packages/              # faster-whisper, ctranslate2, onnxruntime, av, numpy, tokenizers…
    worker/run_worker.py        # 启动入口：按 --engine 调 asr_worker / qwen3_asr_worker
    worker/dsh_pet_voice_chat/  # 构建时从同一 commit 拷贝的纯 stdlib 工作进程模块
                                # （asr_worker.py, qwen3_asr_worker.py, language_options.py）
    runtime.json                # {id, version, engine, built_from_commit, python_version}
  ```
- 工作进程模块只依赖标准库（`asr_worker.py` / `qwen3_asr_worker.py` 顶层仅 stdlib，ML 库惰性导入），因此**不需要把整个 `dsh_pet_voice_chat` 装进运行时**，拷贝 3 个纯 stdlib 文件即可，版本随运行时包锁定。
- `LocalAsrServiceManager` 改动：
  - 新增「运行时解析」顺序：① 设置里手填的「本地服务目录」（保留高级选项）→ ② 已安装的运行时包（`runtimes/<id>/<ver>/python/python.exe` + `worker/run_worker.py`）→ ③ 开发/源码环境的当前解释器 → ④ `not_installed`；
  - `_build_command()` 相应返回 `[runtime_python, run_worker.py, --engine, ..., --model-dir, ...]`；
  - `_dependency_available()` 改为检查「运行时是否就绪」而非 `find_spec`（冻结环境里 `find_spec` 永远 False）。
- 两个运行时包：
  - `asr-runtime-whisper`：CPU 优先（ctranslate2 CPU + int8；large-v3-turbo 在 CPU 上可用），预计 0.4–0.8 GB；GPU 加速作为可选 `asr-runtime-whisper-cuda`（cuBLAS/cuDNN DLL）暂缓。
  - `asr-runtime-qwen3`：`torch`（cu128）+ `transformers` + `qwen-asr` + `accelerate`，预计 3–4 GB，分 2–3 卷；仅对显存 ≥ 8 GB 的 NVIDIA 用户展示（`voice_plan` 已按显存分级）。
- 构建：新增 `scripts/build_voice_runtime.py`（在独立 CI job `build-voice-runtimes.yml` 手动/tag 触发，产出 zip 分卷 + sha256 + 清单片段），构建时 `pip download/install --require-hashes` 锁定版本；构建完在干净目录做冒烟：`python.exe worker/run_worker.py --selftest`（import 引擎 + 加载 1 秒静音 PCM）。
- 兼容：运行时包 `min_app_version` 与 `built_from_commit` 写入 `runtime.json`；核心包版本升级导致 worker 协议变化时，清单提升运行时包版本并要求重下。

### 3.4 安装流程与体验（统一走现有组件框架）

1. **检测**：启动/进入设置/进入向导时只做只读检测（GPU、空闲显存、磁盘、已装组件），不联网下载。
2. **推荐**：沿用 `pet/voice_components.py::voice_plan()` 分级（`local_both` / `local_asr_cloud_tts` / `cloud` / `local_whisper_cloud`），在向导与设置页给出「推荐方案 + 预计下载大小 + 磁盘占用」。
3. **同意**：`ComponentConsentDialog` 必须展示：组件名与版本、下载大小/解压占用、安装路径、许可名称、磁盘预检结果、是否需要 NVIDIA 显卡；用户勾选后才开始。
4. **下载**：`VoiceComponentJob` 后台线程；`.part` 续传（Range）；逐镜像回退；每卷完成即校验 `size + sha256`；校验失败删该卷重试；进度/取消经队列回传（现有机制）。
5. **安装**：解压到 `cache/voice_components/staging-<id>-<uuid>/` → 校验目录结构（如 `python.exe` + `worker/run_worker.py`，或模型 `model.bin` + `config.json`）→ 原子 rename 到目标目录 → 写 `installed.json`（id、version、sha256、installed_at、files 摘要）→ 清理压缩包与 staging。
6. **失败**：错误码分类（`network` / `hash_mismatch` / `disk_insufficient` / `extract_failed` / `gpu_unsupported` / `runtime_missing`）→ 中文可行动文案 + 「重试」/「改用豆包云」/「打开安装指引」。
7. **取消**：保留 `.part` 供续传，清理 staging；不写 `installed.json`。
8. **更新/修复/卸载**：设置页组件列表显示已装版本与占用空间，支持「重新检测」「更新」「卸载」；卸载删目录 + 清 `installed.json`；`--uninstall-data` 时按组件汇总大小询问是否保留。
9. **离线安装**：状态卡增加「从本地文件安装…」，选择已下载的组件压缩包/分卷目录，按清单校验 sha256 后走同一安装流程（适合无网/内网机器）。
10. **代理**：下载统一走 `build_url_opener`（尊重系统/环境变量代理），回环地址不走代理。

### 3.5 完整性校验升级

- `WHISPER_FILES` / `QWEN3_FILES` 从 `(name, size)` 升级为 `(name, size, sha256)`；值从 HuggingFace LFS 元数据取一次并钉死（`revision` 已钉 commit，天然稳定）。
- `_files_ready` 改为校验 size + sha256（sha256 首次可懒校验：文件存在且 size 对时按需校验并缓存结果，避免每次启动哈希 1.6 GB）。
- 所有组件压缩包/分卷必须校验 sha256（`_download_file` 增加 `expected_sha256` 参数，现有实现只有 size）。
- 已安装组件以 `installed.json` 为准；`component_ready()` 检查「`installed.json` 存在且版本匹配 + 关键文件齐全」，不再只靠文件大小。

### 3.6 目录与清理

```
%LOCALAPPDATA%\dsh-pet-voice-chat\
  models\faster-whisper-large-v3-turbo\
  models\qwen3-asr-0.6b\
  runtimes\asr-runtime-whisper\<ver>\
  runtimes\asr-runtime-qwen3\<ver>\
  packs\tts-gpt-sovits\
  plugins\<plugin_id>\<version>\
  cache\voice_components\          # .part 与 staging，启动时清理超过 7 天的遗留
  components.json                  # 已安装组件索引（id → version/path/installed_at）
```

- 磁盘预检：`download_bytes + unpacked_bytes + 1 GB 余量`，不足直接拒绝并提示所需/可用（现有 `disk_free_mb` 机制扩展）。
- 卸载/升级：覆盖升级不动这些目录；卸载默认保留，询问后才删。

### 3.7 合规

- 每个组件在清单里声明 `license`，同意弹窗展示；已下载组件的许可文本随包放在组件目录（`LICENSE-<id>.txt`）或应用内「关于 → 第三方组件」列出。
- 随包 L0 依赖变更必须同步 `THIRD_PARTY_NOTICES.md` / `THIRD_PARTY_BUNDLE.md`（已有测试守卫）。
- 运行时包若作为本项目 Release 资产再分发（torch、ctranslate2、faster-whisper 等），需在 Release 里附对应许可声明；GPT-SoVITS 仍从上游 HF 直接下载、本项目不再分发（维持现状）。

### 3.8 测试与门禁

- 纯逻辑单测（不联网、不用本地 HTTP 也可）：清单解析与 schema 校验、`min_app_version` 过滤、`requires` 拓扑、sha256 不匹配拒绝、`.part` 续传、磁盘预检、运行时解析顺序、`installed.json` 读写与卸载、离线安装路径。
- 本地 `http.server` + `file://` 集成测试：模拟镜像 404/断流/篡改内容，验证回退与拒绝。
- CI 可选 job：构建运行时包并跑 `--selftest`（冒烟 import + 1 秒静音转写），防止 wheel 版本漂移。
- `components-index.json` 一致性测试：清单里每个组件的 `install_dir` 为相对路径、`parts` 非空、sha256 为 64 位十六进制、`urls` 均 https 且在主机白名单内。

---

## 4. 分期实施

### P0 — 首个「正经安装包」闭环（不改功能，只补发行工程）

> **实施状态（2026-12-28）：✅ 已完成、已提交并发布**——`v0.1.0`（2026-12-27）与 `v0.1.1`（2026-12-28）均通过 `build-windows.yml` 干净 CI 构建、安装器冒烟与 Release 发布；`PR Test`（Windows 分片）全绿；本机实机验收（安装/启动/卸载、`--self-check`、目录导入、插件安装激活）通过。

1. ✅ `scripts/build_onedir.ps1`：新增 `release` 变体（`Name=dsh-pet-voice-chat`，默认），其余变体保留但 CI 不构建；暂存角色素材时排除 `frameseq`（帧序列改由设置页按 `packs-index.json` 分件下载，产物上限 700 MiB）。
2. ✅ `packaging/dsh-pet-voice-chat.iss`：默认名去后缀；`OutputBaseFilename=dsh-pet-voice-chat-setup`；`[Run]` 加 `skipifsilent`。
3. ✅ `pet/updater.py`：`select_windows_installer` 新资产名 + 旧名回退（`_windows_installer_candidates`）；对应测试已更新（`tests/test_updater.py`）。
4. ✅ `pet/config.py`：迁移链补 `dsh-pet-voice-chat-webm-chat` / `dsh-pet-standalone-webm-chat` → `dsh-pet-voice-chat`；`packaging/pet_entry*.py` 卸载目标同步接管旧变体目录，`DSH_PET_UNINSTALL_SILENT=1` 时无交互默认保留数据。
5. ✅ `requirements-build.txt`（钉 `pyinstaller==6.22.3`）；`.github/workflows/build-windows.yml` + `pr-test.yml`；`tests/test_ci_workflows.py` 重写为 Windows 单端契约。
6. ✅ `scripts/gen_update_manifest.py`（`--write` / `--check` / `--check-tag`，同时写 `SHA256SUMS.txt`）；`scripts/gen_version_info.py` 生成 PyInstaller 版本资源（原计划的 `packaging/version_info.txt` 模板改为运行时生成）。
7. ✅ `scripts/verify_installer.ps1`（静默安装 → 冻结 `--self-check` → 静默卸载保留数据；备份/恢复 HKCU Run 自启项）。
8. ✅ 签名占位：`scripts/sign_windows.ps1`（无证书跳过 exit 0）。
9. ✅ 编排：`scripts/build_release.ps1`（构建 → 签 exe → zip → 安装器 → 签安装器 → 冒烟 → 清单）。
10. ✅ 冻结自检：`packaging/frozen_selfcheck.py` + 两个入口 `--self-check` 路由（在 `import pet.app` 之前）。
11. ✅ 文档：`docs/ONEDIR_PACKAGING.md` 更新为 Windows 单变体发行口径；本策略文档补决策记录与借鉴落点；README 已补「安装与下载（Windows）」（SmartScreen 说明、`SHA256SUMS.txt` 校验、更新与插件安装/激活入口）。

**验收（已通过）**：打 tag `v0.1.0`（2026-12-27）与 `v0.1.1`（2026-12-28）后 Release 自动产出 `dsh-pet-voice-chat-setup.exe` + `portable.zip` + `SHA256SUMS.txt` + `update.json`；在干净环境（无 Python）安装 → 启动桌宠 → 卸载（数据保留/删除两条路径）均验证通过。

### P1 — 组件清单 + 本地语音运行时（whisper）

1. `components-index.json` + `pet/voice_components.py` 清单加载（远端多源 + 随包快照兜底）。
2. 校验升级：`_download_file` 支持 sha256；模型文件 sha256 钉死。
3. `scripts/build_voice_runtime.py`（先做 whisper CPU 运行时包）+ CI job。
4. `dsh_pet_voice_chat/asr_service.py` 运行时解析顺序改造 + `_build_command` 改造。
5. 设置页/向导：组件状态卡接入运行时包（「需先安装运行时」提示、依赖顺序）。
6. 测试与文档：`LOCAL-ASR-安装指引.md` 改写为「一键安装」为主、手动目录为高级选项。

**验收**：全新 Windows（无 Python、无 NVIDIA）安装核心包 → 向导下载 whisper 运行时 + 模型 → 本地识别可用；断网/取消/续传/哈希失败路径均有正确提示。

### P2 — Qwen3 运行时 + 组件运维

1. `asr-runtime-qwen3`（cu128，分卷）+ 显存门控展示。
2. 组件「更新 / 修复 / 卸载 / 离线安装」UI 与 `components.json` 索引。
3. `--uninstall-data` 按组件列出占用并询问保留。
4. GPT-SoVITS 安装流程对齐同一清单（下载/解压/校验/卸载）。

### P3 — 签名与自动更新启用

1. Azure Trusted Signing / OV 证书接入 CI，`signtool verify` 入门禁。
2. 自动更新默认策略评估（仍建议默认关、显式开启）、更新失败回滚演练。
3. 发布说明模板、下载页与校验和公示。

---

## 5. 决策记录（D1–D5 已于 2026-12-27 确认采纳，详见 §0.1）

| # | 决策点 | 建议 |
|---|---|---|
| D1 | 正式发行是否收口为单变体（`release` = 原 webm-chat，名称 `dsh-pet-voice-chat`），gif / no-chat 退出正式发行？ | 是，减少资产与支持面 |
| D2 | 本地语音运行时包是否立项（先 whisper CPU，后 Qwen3 GPU）？ | 是，否则安装版本地语音只剩「手填服务目录」 |
| D3 | 签名方案：现在接 Azure Trusted Signing，还是先发未签名包、后续补？ | P0 留占位、可跳过；有证书即接入 |
| D4 | 组件资产托管：GitHub Releases（分卷 < 2 GiB）+ hf-mirror（模型/GPT-SoVITS）+ ghproxy 镜像，是否再加国内对象存储/网盘镜像？ | 先用现有三线路；国内体验差再补对象存储 |
| D5 | 自动更新默认开关：保持默认关？ | 保持默认关，P3 再评估 |
