# 打包、分发与更新指南（onedir / 安装包 / 在线更新）

## 1. 构建产物与平台

- **正式发行只做 Windows 10/11 x64 单平台**：CI 只构建 `release` 变体，产出 `dsh-pet-voice-chat-setup.exe`（Inno Setup 安装器）与 `dsh-pet-voice-chat-portable.zip`（便携包）。`webm-chat` / `webm` / `gif-chat` / `gif` 变体保留脚本供内部调试，不再进正式发行。
- `release` 变体 = 原 `webm-chat` 能力集（WebM 素材 + AI 聊天），但构建名统一为正式名 `dsh-pet-voice-chat`：exe 名、数据目录 `%APPDATA%\dsh-pet-voice-chat`、自启值名、日志名、安装器名同源；正式版首次启动会接管旧 webm-chat 安装包留下的 `%APPDATA%\dsh-pet-voice-chat-webm-chat` 数据目录（迁移链还包含 `dsh-pet-standalone-webm-chat` 与更早的 `dsh-pet-standalone`）。
- 核心 onedir 由 PyInstaller 自带 CPython 运行时与依赖，不依赖系统 Python；语音 ML 运行时（faster-whisper / qwen-asr / torch / transformers 等）不随核心包分发，`requirements-voice-packs.txt` 仅用于开发环境与本地引擎调试。
- **角色帧序列（frameseq）不随包**：帧序列是 106 段 webm 逐帧解码的无损 WebP（~2 万帧、1.4 GB），改由设置页按 `packs-index.json` 的 core/extra 分件下载；安装包只带源 webm 视频（~54 MB，未装素材包时回退播放）。`build_onedir.ps1` 用 `robocopy /XD frameseq` 暂存 `assets\characters`（暂存树 `build\bundle-assets\characters`），构建不再调用 `check_frameseq_bundle.py`（该脚本保留给打角色包时校验素材源）。产物总大小上限 `audit_dist.MAX_BUNDLE_BYTES = 700 MiB`。
- 本地语音模型（faster-whisper / Qwen3）与 GPT-SoVITS 整合包由用户在首次向导或「模型与 API」的组件状态卡确认后从外部源（hf-mirror / huggingface）下载，存用户数据目录。
- 构建脚本：`scripts/build_onedir.ps1`（Windows，默认 `-Variant release`；`webm-chat` / `webm` / `gif-chat` / `gif` 为内部变体）；`scripts/build_linux.sh`、`scripts/build_macos.sh` 为历史保留脚本，不参与发行。chat 变体与 no-chat 变体（no-chat 用 `--exclude-module pet.chat`）。旧 webm 变体安装器 AppId 为 `{ED2590E4-A968-4E8D-B7C4-75DFE012D0E9}`（与正式安装器 `{3424d6cc-af3c-4383-8797-ab520b923aa6}` 不同，不能共用）。
- 正式发行编排：`scripts/build_release.ps1`（onedir release 构建 → 签 exe → portable zip → ISCC 安装器 → 签安装器 → `scripts/verify_installer.ps1` 安装/自检/静默卸载冒烟 → `scripts/gen_update_manifest.py --write/--check` 生成并校验 `update.json` 与 `SHA256SUMS.txt`）；CI 入口 `.github/workflows/build-windows.yml`（`v*` tag 推送发布 Release 并把 `update.json` 提交回 master；手动 dispatch 只构建不发布），PR 门禁为 `.github/workflows/pr-test.yml`（ruff + `scripts/ci_shards.py` 分片）。已发布 `v0.1.0`（2026-12-27）与 `v0.1.1`（2026-12-28），`update.json` 当前为 `0.1.1`（资产含 `dsh-pet-voice-chat-setup.exe`、`dsh-pet-voice-chat-portable.zip` 的 `urls` / `size` / `sha256`）。
- 版本与签名：版本唯一来源 `pet/__init__.py::__version__`，发布 tag 必须等于 `v<version>`；`scripts/gen_version_info.py` 生成 PyInstaller `--version-file`（`FileVersion` / `ProductVersion` / 中文产品名）；`scripts/sign_windows.ps1` 在提供 `DSH_SIGN_PFX_BASE64` / `DSH_SIGN_PFX_PASSWORD` 时签名并校验，否则打印跳过、产出未签名包（P0 不阻塞）。
- 冻结自检：`<exe> --self-check [--self-check-out report.json]`（`packaging/frozen_selfcheck.py`）在冻结进程内验证关键运行时 import、随包资源与 ffmpeg，安装器冒烟与 CI 都调用它。
- 产物校验命令：
  - `python scripts/verify_bundle_runtime.py --environment`（构建环境依赖检查）
  - `python scripts/verify_bundle_runtime.py --app-dir <onedir>`（产物模块/资源/ML 禁入/合规文件门禁）
  - `python scripts/audit_dist.py --environment` / `--app-dir <dist>`（发布前审计）
  - `python scripts/release_gate.py --environment` / `--app-dir <dist> --smoke`（发布门禁 + 启动/停止冒烟）
  - `python scripts/gen_update_manifest.py --check`（`update.json` 与产物一致性）
  - `powershell -File scripts/verify_installer.ps1`（安装器静默安装 → `--self-check` → 静默卸载保留数据）

### 1.1 必须显式 hidden-import 的模块

Windows 构建脚本（`scripts/build_onedir.ps1`）的 `--hidden-import` 与 `scripts/verify_bundle_runtime.py::BUNDLED_APP_MODULES` 必须逐项一致（`tests/test_new_modules_packaging.py` 守卫）。当前清单：

`dsh_pet_voice_chat.gpu_gate`、`dsh_pet_voice_chat.asr_filter`、`pet.onboarding_wizard`、`pet.voice_components`、`pet.voice_fallback`、`pet.voice_fallback_dialog`、`pet.settings_environment`、`pet.settings_draft`、`pet.settings_memory_domain`、`pet.settings_plugins_domain`、`pet.plugin_card`、`pet.plugin_settings_dialog`、`pet.plugin_update_panel`、`pet.voice_component_ui`、`pet.voice_component_consent`、`pet.provider_templates`、`pet.memory.service`、`pet.memory.store`、`pet.memory.migrate`、`pet.memory.policy`、`pet.memory.retrieval`、`pet.memory.embedding`、`pet.memory.extract`、`pet.memory.consolidate`、`pet.memory.scheduler`、`pet.memory.sinks`、`pet.memory.voice_adapter`。

仅 chat 变体要求（`CHAT_APP_MODULES`）：`pet.chat.ai_context`、`pet.chat.http_pool`。Windows 专属兜底：`win32ctypes.pywin32.win32cred`（keyring 后端依赖）。只有经 `importlib` / 字符串模块名动态加载、或运行时 seam 挂载导致 PyInstaller 静态分析收不全的模块，才必须同步构建脚本与门禁清单；普通静态 `from` 导入（包括函数体内静态 `from pet.tts.weights_sync import ...`）会被 PyInstaller 自动跟随收录。非 provider 的 `pet/tts/` 辅助模块（如 `weights_sync.py`）不要放进 `pet/tts/__init__.py` 注册列表。

### 1.2 随包资源与合规

- `--add-data` 固定项：`assets/icon.ico`、`assets/sounds`、`assets/chat`、`assets/big_blue_fat_fish`、`pet/menu_templates`、`pet/persona_presets`、`integrations`、`resources/memory_models`（bge-small-zh int8 ONNX + tokenizer，SHA256/大小门禁）、`resources/rapidocr_models` 与 rapidocr 配置、`LICENSE`、`THIRD_PARTY_NOTICES.md`、`PRIVACY.md`、`TRADEMARK.md`、`THIRD_PARTY_BUNDLE.md`。
- 产物门禁 `verify_bundle_runtime.py` 必须通过：核心运行时模块存在（缺项退出码 4）、合规文件非空、memory 模型资源通过（退出码 6）、禁止 ML 模块/目录进入冻结产物（`faster_whisper` / `ctranslate2` / `torch` / `transformers` / `qwen_asr` 等，退出码 7）、桥接插件 `integrations/dsh-pet-bridge/package.json` 零运行时依赖。
- 构建脚本（Windows 的 `build_onedir.ps1`；历史保留的 `build_linux.sh` / `build_macos.sh` 同口径）校验 LICENSE / THIRD_PARTY_NOTICES.md 随包；新增第三方依赖须同步 `THIRD_PARTY_NOTICES.md` 与 `THIRD_PARTY_BUNDLE.md`（`tests/test_packaging_keyring_notices.py`、`tests/test_verify_rapidocr_models.py` 守卫）。
- 运行期窗口图标清单（`pet/application_icon.py::APPLICATION_ICON_RELATIVE_PATH`）通过 `--add-data` 把 `assets/icon.ico` 打进 Windows 产物，窗口/设置窗标题栏图标由 `load_application_icon()` 读取；构建脚本接线与安装器图标由 `tests/test_application_icon.py` 守卫。

### 1.3 Windows 安装器

- `packaging/dsh-pet-voice-chat.iss`（Inno Setup）读取 `PRIVACY.md` / `THIRD_PARTY_BUNDLE.md` 作为许可/隐私页，版本号唯一来源 `pet/__init__.py`（`MyAppVersion` 由 `build_release.ps1` 以 `/DMyAppVersion=<version>` 注入，不能写死第二处）；默认 `MyAppShortName=MyAppExeName=dsh-pet-voice-chat`、输出 `dsh-pet-voice-chat-setup.exe`、`[Run]` 带 `skipifsilent`（静默安装/在线更新不自动拉起应用）。
- 中文语言文件随仓放在 `packaging/ChineseSimplified.isl`（取自官方 issrc 仓库，Inno Setup License），`.iss` 用 `{#SourcePath}\ChineseSimplified.isl` 引用：Inno Setup 官方安装包**不自带**中文 `.isl`，写 `compiler:Languages\ChineseSimplified.isl` 会在干净构建机 / CI 上编译失败。
- 安装器支持 `--stop` / `--uninstall-cleanup` / `--uninstall-data`（卸载时询问保留配置/记忆/模型；`DSH_PET_UNINSTALL_SILENT=1` 时无交互默认保留，供 CI 冒烟与 `/VERYSILENT` 卸载）/ `--settings`（在 `import pet.app` 前分流）；应用开机自启不依赖 `start /D`。
- 入口脚本：`packaging/pet_entry.py`（chat 变体与正式 `release` 变体）与 `packaging/pet_entry_no_chat.py`（no-chat 变体）；`--self-check` 与 `--settings` / `--ocr-worker` / `--local-asr-service` 一样在 `import pet.app` 之前分流。

### 1.4 本地语音组件（运行时下载，不随包）

- `pet/voice_components.py` 为单一来源：faster-whisper 模型落 `<数据目录>/models/faster-whisper-large-v3-turbo`，Qwen3 模型落 `<数据目录>/models/qwen3-asr-0.6b`（安装版实测在 `%LOCALAPPDATA%\dsh-pet-voice-chat\models`，自动查找列表已含该路径），GPT-SoVITS 整合包落 `<数据目录>/packs/tts-gpt-sovits` 或在设置中手填的已有目录（目录导入：`voice_chat_tts_service_dir` 指向含 `api_v2.py` + `runtime/python.exe` 的目录即识别为就绪）。
- 安装：`VoiceComponentJob` 后台线程下载（`.part` 续传、声明大小校验、磁盘空间预检、原子替换），进度/取消/失败通过纯 Python 队列回传；GUI 侧 `VoiceComponentStatus` + `ComponentConsentDialog` 负责许可确认与展示。就绪判定只走 `component_ready()`；本地模型发现同时兼容既有模型缓存目录。

## 2. 更新与分发

### 2.1 两个通道（互不覆盖）

`pet/updater.py::UpdateManager` 管理两条通道，各自缓存与失败退避在 `update_channels.json`：

- `app`（应用更新）：稳定版频道；启动时每次运行检查一次；自动更新默认关闭（仅空闲且语音服务未运行时执行）；安装包保留上一版用于失败恢复。
- `plugin`（插件更新）：仅已安装且启用的插件；支持远程索引（设置「插件 → 更新源设置…」弹窗（`pet/plugin_update_panel.py::PluginUpdatesDialog`）的 `plugin_update_index_url`，https 地址或本地索引文件路径）与索引条目里的 `package {url, sha256, size}` 下载信息；安装/更新强制 Ed25519 签名与插件目录 SHA-256 完整性校验；公开核心不 import 私有插件包，插件安装到插件目录并由 `PluginHost` 加载。
- 插件安装与管理：设置「插件」页提供「安装插件包…」「从文件夹安装…」、刷新与「更新源设置…」入口，每插件一张图标卡片（启用/停用、显式功能开关（如 `live_danmaku` 默认关闭）、运行状态/诊断/许可徽标）与独立「设置」弹窗（许可与激活 + 声明式字段）；`PluginHost` 通过 manifest 的 `features` 预声明在启动前就能展示功能目录。首次安装使用 `updater.install_plugin_package(..., allow_new=True, require_signature=True)`，旧版本目录保留用于回滚。`PluginHost` 只从 `default_plugins_dir()/<plugin_id>/<version>/` 加载已安装目录（不直接加载仓库源码目录），同版本号包重复安装默认返回 `up_to_date` 不替换——本地改插件调试时须升版本号重签安装（私有 dsh-pet-live 仓内用其构建脚本（在该仓根目录运行 scripts/build_plugin_package.py，带 --sign <私钥文件> 与 --update-manifest）构建），或对本地已有插件目录调用 `install_plugin_package(..., force=True)`，重启插件/应用后生效。
- 插件签名口径：签名内容为去掉 `integrity.signature` 与 `integrity.signed` 后的 manifest 规范化 JSON（`sort_keys=True`、紧凑分隔、UTF-8）；`integrity.sha256` 覆盖插件目录内除根 `manifest.json` 外的文件内容；`integrity.algorithm` 固定为 `ed25519`；索引条目的 `package` 字段不参与 manifest 签名验证。官方公钥内置为 `pet.plugin_api.PLUGIN_TRUSTED_PUBLIC_KEY`。
- 插件目录与状态路径（2026-12-20 收口）：代码目录单一来源 `plugin_host.default_plugins_dir()`（`DSH_PET_PLUGINS_DIR` 优先，否则 `%LOCALAPPDATA%`）；状态文件 `plugin_host.default_state_path(config_dir)`。`updater.resolve_plugins_root` 不再回落 `config.dir/plugins`；`updater.plugin_enabled` 只读宿主状态文件（不再认 `feature_activation` / `plugins` / `plugin_<id>_enabled` / 插件目录里的 `state.json`、`enabled.json`）。
- 清单校验单一来源：`updater.parse_plugin_manifest` 是 `plugin_api.parse_manifest` + `check_compatibility` 的薄封装，验签委托 `plugin_host.verify_ed25519`，`updater.PluginManifestError` 即 `plugin_api.PluginManifestError`——更新通道与宿主对同一份 manifest 结论一致。
- 插件钥匙串命名空间：插件只能读写 `plugin/<plugin_id>/…`；manifest 的 `legacy_keyring_refs` 声明的旧引用只放行读 / 清除 / persisted，写一律拒绝；其它引用全部拒绝并记 `keyring_denied` 诊断（宿主级 `keyring_*` 带 `plugin_id` 复核前缀）。

本地语音组件由 `voice_components` 下载/安装，不参与更新通道。

### 2.2 分发与合规边界

- 公开核心 MIT；私有直播插件 `dsh-pet-live` 独立仓库维护，7 天试用 + 一次性买断仅约束插件能力，不改变核心开源许可。
- 下载源、更新清单（`update.json` / Releases）与角色素材包（`packs-index.json`）发布时保持口径一致：`update.json` 由 `scripts/gen_update_manifest.py` 从真实产物生成（含 `dsh-pet-voice-chat-setup.exe` 与 `dsh-pet-voice-chat-portable.zip` 的 `urls` / `size` / `sha256`），tag 推送时随 Release 附件上传并同步回 master（更新器直拉 `raw.githubusercontent.com` / 镜像与 jsDelivr 兜底）；角色素材页由 `pet/character_packs_page.py` 读取 `packs-index.json` 与本地已安装包。
- **桌面更新包目录强制同步**：每次构建或推送新版本更新包时，必须执行 `scripts/sync_desktop_release.ps1`（本机跑 `scripts/build_release.ps1` 会自动触发；CI 云端发版后加 `-FromRelease` 拉取正式产物），自动将桌面现有 `桌宠更新包V*` 文件夹更名为 `桌宠更新包V<版本号>`，并在其中放入通过 SHA-256 校验的最新 `dsh-pet-voice-chat-setup.exe` 与 `SHA256SUMS.txt`。
- 隐私/商标/第三方许可细节见根目录 `PRIVACY.md`、`TRADEMARK.md`、`THIRD_PARTY_BUNDLE.md`、`THIRD_PARTY_NOTICES.md`。

### 2.3 常见故障

- 产物缺模块（退出码 4）：检查构建脚本 `--hidden-import` 与 `BUNDLED_APP_MODULES` 是否同步，及当前变体是否包含 `pet.chat`；安装版可用 `<exe> --self-check` 查看冻结进程内的 import / 资源 / ffmpeg 明细。
- 合规/资源失败（退出码 6）：检查合规文件是否非空、`resources/memory_models` 是否完整、`integrations/dsh-pet-bridge/package.json` 是否零依赖。
- ML 模块混入（退出码 7）：检查是否误装 `requirements-voice-packs.txt` 到构建环境，或添加了多余 `--collect-all`。
- 插件显示无效/签名失败：确认 `manifest.integrity.algorithm` 为 `ed25519`、包含 `signature`、发布包由匹配私钥签名且目录文件未被改动；索引条目需提供 `package.sha256` 与可下载的 zip 包。
- 语音组件显示未安装：确认 `component_ready()` 的路径（whisper/Qwen3 模型文件、Qwen3 运行时 torch/transformers/qwen_asr、GPT-SoVITS 目录含 `api_v2.py` 与 `runtime/python(.exe)`）。
