# 实时语音桌宠 · dsh-pet-voice-chat

> **定位**：一个**实时语音聊天引擎**——麦克风采集 → 能量端点 → 流式 ASR → LLM 抢跑 → 分句 → 流式 TTS → 播放 → 打断（barge-in）→ 外部回合仲裁 → 多轮上下文。
> **桌宠是默认输出适配器**：同一套核心引擎可挂桌宠（PySide6 悬浮窗 + 气泡字幕），也可被任意无界面的宿主复用。

当前版本：**v0.1.3**（正式发行仅 Windows 10/11 x64）。

---

## 安装与下载（Windows）

- **安装器（推荐）**：从 [GitHub Releases](https://github.com/void-HaoNan/dsh-pet-voice-chat/releases/latest) 下载 `dsh-pet-voice-chat-setup.exe`，双击安装到 `%LOCALAPPDATA%\Programs\dsh-pet-voice-chat`（每用户安装、无需管理员权限；卸载时询问是否保留配置/记忆/模型）。
- **便携包**：`dsh-pet-voice-chat-portable.zip` 解压即用，数据仍写 `%APPDATA%` / `%LOCALAPPDATA%`（不写程序目录）。
- **校验**：Release 附 `SHA256SUMS.txt` 与 `update.json`，可核对下载包 SHA-256。
- **SmartScreen**：当前版本未做 Authenticode 签名（签名通道已预留，接入后自动签名）；首次运行若提示「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」。
- **更新**：启动时检查一次新版本（GitHub Releases + `update.json`，jsDelivr `@master` 兜底）；自动更新默认关闭，可在 **设置 → 更新** 手动检查或下载安装。
- **插件**：私有直播插件 `dsh-pet-live` 不随安装包分发；在 **设置 → 插件 → 安装插件包…** 选择已签名的插件 zip 安装，启用后在插件「设置」弹窗的许可卡片开始试用或输入离线激活码（`DSHL1.…`）。

---

## 快速开始

1. 安装依赖：`python -m pip install -r requirements.txt`（桌面端还需 PySide6；本地语音 ML 运行时见 `requirements-voice-packs.txt`，**不要装进打包环境**）。
2. 启动桌宠：`python -m pet`（或双击 `run.bat`）。
3. 首次启动会打开 5 步向导：**欢迎 → 服务商与 API Key → 语音输入 → 语音合成 → 完成**，按提示填写即可；也可跳过，稍后在设置里配置。
4. 手动配置对话模型：打开 **设置 → 模型与 API → 对话模型**，填写服务商名称、API 地址、模型与 API Key（可点眼睛显示/隐藏，可点「获取模型列表」拉取并点选，也可点「添加」按 DeepSeek / OpenAI 兼容 / 自定义模板新建），点「连接测试」确认可用后，点侧栏底部 **保存并退出**。托盘菜单的「AI 设置」也会直接打开这一页。
5. 语音可选两种方式（三种语言：中文 / 英语 / 日语）：
   - **豆包云**：在「语音对话 → 语音合成 / 语音识别」填写豆包语音 Key（识别与合成共用一把 Key，需在豆包控制台同时开通两项服务；豆包云实时识别仅支持中文、英语）。
   - **本地语音**：在向导或「语音对话」的语音组件状态卡里下载安装 faster-whisper / Qwen3 识别模型或 GPT-SoVITS 合成整合包；模型与整合包存本机（`%LOCALAPPDATA%\dsh-pet-voice-chat\models` 与 `packs/tts-gpt-sovits`）。已有模型或整合包时，可在「语音对话」的「本地识别服务（高级）」「本地合成服务（高级）」里手填已有目录（GPT-SoVITS 整合包目录、ASR 模型目录）直接导入，无需重新下载。本地服务由桌宠按需启动，已运行的 GPT-SoVITS 只当客户端目标，不接管、不杀。

**设置生效**：绝大多数设置在「保存并退出」后立刻生效；关闭窗口（X）也会保存草稿，但只写本次在设置窗里改动过的键，不会覆盖窗口开着期间托盘/右键菜单改过的其它设置；焦点在输入框或「?」浮层里时按 Esc 只先结束编辑/关闭浮层。**少数几项要重启或重新登录才生效**——三个例外：`允许桌宠跨屏`（重启后生效）、`直播捕获兼容`（重启后生效）、`帧率采集权限`（加入性能日志用户组后需注销/重新登录）。保存失败或未保存草稿会在侧栏主按钮显示白点提示。

---

## 架构

```mermaid
flowchart LR
    subgraph CORE["核心 dsh_pet_voice_chat/（仅 stdlib + aiohttp，零 Qt）"]
        MIC[mic 麦克风采集] --> EP[endpoint 能量端点]
        EP --> ASR[asr 流式 ASR<br/>豆包云 / 本地服务]
        ASR --> SVC[service 编排<br/>抢跑 / generation 令牌 / 抢断]
        LLM[llm 适配注入<br/>当前聊天 Provider] --> SVC
        SVC --> SPLIT[speech_text 分句]
        SPLIT --> TTS[tts provider<br/>豆包云 3.0 / 本地 GPT-SoVITS]
        TTS --> PLAY[player + winmm<br/>waveOut 流式 PCM]
        PLAY --> BARG[barge_in<br/>能量阈×3 / 200ms / 尾 guard]
        BARG --> SVC
        SVC <--> CTX[context 多轮上下文<br/>默认 12 轮 / 4000 字（可配）<br/>带时间戳与说话人标签]
    end

    subgraph ADAPTER["默认输出适配器 pet/（PySide6 / Qt）"]
        FACTORY[pet/voice_factory.py<br/>装配 + QtScheduler + secrets + chat]
        UI[pet/voice_chat/settings_page.py<br/>语音行为设置]
        MODELUI[pet/settings_model_api.py<br/>模型与 API 域]
        VOICEUI[pet/voice_components.py<br/>本地语音组件检测/安装]
        PETUI[桌宠窗口 / 气泡字幕 / 菜单 / 更新]
    end

    FACTORY --> SVC
    VOICEUI --> FACTORY
    MODELUI --> VOICEUI
    SVC -.on_sentence / on_interrupt.-> PETUI
```

- **核心包 `dsh_pet_voice_chat/`**：`mic` `endpoint` `asr` `asr_worker` `qwen3_asr_worker` `asr_service` `asr_filter` `tts` `tts_service` `player` `winmm` `barge_in` `service` `context` `arbiter` `hwprobe` `gpu_gate` `trace` `scheduler` `speech_text` `secrets` `language_options`。只依赖 Python 标准库 + `aiohttp`（惰性导入）；不 import `PySide6` / `pet.*`。
- **上下文、时间与说话人**：语音每轮在最新用户消息动态附带当前日期/星期/时间/时区与距上次对话间隔（`<time_context>`，不改静态人设前缀）；历史条目持久化时间戳与来源/信任/说话人标签，送模型时用户消息带时间前缀、弹幕等外部条目标注昵称并包不可信定界，模型能分清「主人说的」与「某个弹幕说的」。
- **桌宠适配器 `pet/`**：`pet/voice_factory.py` 从配置、钥匙串与当前聊天 Provider 装配服务并注入 Qt seam；`pet/voice_chat/` 是语音对话行为设置页；`pet/settings_model_api.py` 装配「模型与 API」；其余是桌宠本体（动画、气泡、菜单、角色包、记忆、更新等）。直播弹幕插件在私有仓 `dsh-pet-live`，公开核心只保留插件 API 与外部回合提交协议。
- **语音组件**：`pet/voice_components.py` 判断本机是否已安装并执行下载（faster-whisper / Qwen3 模型与 GPT-SoVITS 整合包）；`pet/voice_component_ui.py` 显示已安装/未安装并提供下载安装入口。

---

## 设置速览

- **模型与 API**：对话模型使用向导式表单（服务商 / 服务商名称 / API 地址 / 模型 / API Key / 连接测试结果条），「添加」可按模板新建服务商或复制当前服务；深度思考与联网、视觉能力、生成参数（高级）分节；语音识别 / 语音合成主视线只留引擎、语言、音色或参考音频/权重，服务地址、安装目录、自启等收进「本地识别服务（高级）」「本地合成服务（高级）」；本地组件用状态卡显示已安装 / 未安装 · 约 N GB。
- **AI 与对话**：人设提示词、场景扮演、系统通知、助手回复朗读、对话窗口外观（现代窗支持附件视觉模型解析、每条回复「重新生成」与时间显示、按会话独立草稿、停止生成保留已生成文本；联网开启时纯问时间/日期直接走本地时间不调检索规划器）。
- **记忆**：按角色保存在本机同一 SQLite 库，支持关键词 + 语义向量召回（共享本地 bge-small-zh 编码器）与外部内容信任隔离；语音只把筛选后的个人事实以派生信任写入，「记住偏好：/记住教训：/记住话题：/记住：」在文字聊天、快速对话、语音里都作为手动记忆写入；手动记忆不会被自动整理/淘汰删除（上限淘汰只软归档派生条目可恢复）。记忆管理支持防抖搜索、「新增记忆」、编辑层级、导出/后台导入、归档视图与冲突替换恢复。
- **语音对话 / 语音 / 功能 / 自动化与联动 / 文件识别 / 更新**：语音对话只留行为与上下文行（开关、打断、气泡、主音量、设备、断句、上下文轮数/字符数、清空对话记忆）；开启「启用语音对话」会自动带上硬依赖「AI 对话」（`chat`），否则模块会被依赖阻塞而不生效；语音报时与节日提醒共用模型与 API 的合成配置；功能模块由「功能」域启用/停用；插件安装用「插件 → 安装插件包…」（zip 或文件夹，Ed25519 验签），更新源在「插件 → 更新源设置…」弹窗配置；更新页管应用更新、插件更新通道及本机环境体检。
- **菜单与插件**：右键菜单编排只显示当前平台与功能模块可用的动作（不残留「不可用」灰项），所有动作显示中文名，「恢复默认布局」需确认。插件卡片显示启用开关、子功能开关（均贴卡片右侧）、许可/签名徽标和直播源连接状态行；插件「设置」弹窗只放声明式配置与动作按钮（直播插件提供扫码登录、启动/停止直播、测试连接、组件安装与清除 Cookie 等），后台动作进度每 1.5 秒自动刷新。
- 所有设置行只显示标题 + 控件，完整说明点标题行右侧「?」查看；窄窗口（最小 720×500）与深色主题均按设计规范校验不裁切。

### 全局快捷键

在 **设置 → 互动 → 快捷键** 配置三个动作的全局快捷键：

- 三个动作：**AI 对话**、**看看屏幕**、**截图提问**；默认全空（不绑定）。
- 录入时必须有修饰键（Ctrl / Alt / Shift / Win 之一），单个字母会被拒绝，避免抢走系统输入。
- 只有 Windows 会真正注册全局热键；其它平台可以保存，但不会注册。

### dsh 服务自启

**随桌宠启动 dsh 服务**：设置「常规 → 启动项（高级）」中的「随桌宠启动 dsh 服务」开关控制桌宠启动后是否自动拉起 dsh：本项要同时开着 **DSH 联动**才会自启，联动关着时 **不会拉起**（没有消费者，拉起只是白占一个进程）。关闭本项后不再自动拉起；已经跑起来的服务不因此退出，**例外**是刚在拉起**探测期间**关掉本项——那一次刚拉起的实例会被立刻收掉；稳态下要等桌宠退出或关闭 DSH 联动时才收口。桌面端是你自己的应用，桌宠退出或关闭本项都不会结束它。此设置影响所有桌宠。

---

## 数据与隐私

- 数据目录：`%APPDATA%\dsh-pet-voice-chat`（配置、会话、记忆数据库、角色素材、插件状态 `plugins.json`、插件数据/许可 `plugin-data/<插件 id>/`）与 `%LOCALAPPDATA%\dsh-pet-voice-chat`（模型 `models/`、GPT-SoVITS `packs/`、插件代码 `plugins/<id>/<version>/`、缓存）。旧版 `dsh-pet-standalone` 与旧 webm-chat 变体目录在首次启动时自动迁移到新名（旧路径保留目录联接，已装插件无需重装）。macOS / Linux 仅源码运行时有各自数据目录，正式发行仅 Windows。
- 密钥只进系统 keyring（豆包云语音 `voice_chat/doubao_key`、各聊天 Provider 的 `provider/<id>`、搜索 API Key、插件许可与直播弹幕 cookie 在插件命名空间）；不写入 `config.json`、不写日志。API Key 只接受 ASCII 字符，含中文等非 ASCII 字符会提示重新填写（不会误报「API 地址无效」）。
- 零遥测；详细的外发数据与接收方见 [PRIVACY.md](PRIVACY.md)。

---

## 开发与测试

```powershell
.venv/Scripts/python.exe -m ruff check pet tests scripts
.venv/Scripts/python.exe -m pytest tests/test_xxx.py -q
.venv/Scripts/python.exe -m pytest -q          # 全量（含 Qt 层，较慢）
```

无头环境设置 `QT_QPA_PLATFORM=offscreen`。开发流程、行为不变量与验证纪律见 [AGENTS.md](AGENTS.md)；设计规范见 [docs/DESIGN-SPEC.html](docs/DESIGN-SPEC.html)；文档总索引见 [docs/INDEX.md](docs/INDEX.md)。

---

## 打包与发布

- **正式发行仅 Windows 10/11 x64**：唯一发布编排 `scripts/build_release.ps1`（onedir `release` 变体 → 签名占位 → 便携 zip → Inno Setup 安装器 → 安装器冒烟 → 生成/校验 `update.json` 与 `SHA256SUMS.txt`）；`scripts/build_onedir.ps1` 默认 `-Variant release`（`dsh-pet-voice-chat.exe`），`webm-chat` / `webm` / `gif-chat` / `gif` 为内部变体；`build_linux.sh` / `build_macos.sh` 为历史保留脚本，不参与发行。本地语音 ML 运行时不进核心包，由用户在向导/设置中按需下载。
- **CI**：`.github/workflows/pr-test.yml`（Windows 单端：ruff + `scripts/ci_shards.py` 四片 + webm 生命周期）与 `.github/workflows/build-windows.yml`（`v*` tag 推送发布 GitHub Release 并把 `update.json` 提交回 `master`；手动 dispatch 只构建不发布）。
- **角色帧序列不随包**：`frameseq`（~1.4 GB 无损 WebP）由设置页按 `packs-index.json` 分件下载，安装包只带源 webm 视频（~54 MB 回退）；产物上限 `audit_dist.MAX_BUNDLE_BYTES = 700 MiB`。
- 冻结自检：`<exe> --self-check [--self-check-out report.json]` 检查冻结进程内关键 import、随包资源与 ffmpeg。
- 产物门禁：`scripts/verify_bundle_runtime.py`、`scripts/audit_dist.py`、`scripts/release_gate.py`、`scripts/verify_installer.ps1`；策略与依赖分层见 [docs/PACKAGING_AND_DEPENDENCY_STRATEGY.md](docs/PACKAGING_AND_DEPENDENCY_STRATEGY.md)，构建细节见 [docs/ONEDIR_PACKAGING.md](docs/ONEDIR_PACKAGING.md)。
- 合规与许可：[PRIVACY.md](PRIVACY.md)、[TRADEMARK.md](TRADEMARK.md)、[THIRD_PARTY_BUNDLE.md](THIRD_PARTY_BUNDLE.md)、[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)、[LICENSE](LICENSE)。

---

## 本地语音安装指引

- [LOCAL-ASR-安装指引.md](LOCAL-ASR-安装指引.md)
- [GPT-SOVITS-安装指引.md](GPT-SOVITS-安装指引.md)
