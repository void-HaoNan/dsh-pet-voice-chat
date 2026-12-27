# -*- coding: utf-8 -*-
"""CI 工作流结构门（Windows 单平台：PR 门禁 + 发布构建，2026-12-27 重写）。

**为什么需要这个文件**：`.github/workflows/pr-test.yml` 与 `build-windows.yml` 是
门禁与发布的唯一入口，但它们的正确性此前没有任何自动化覆盖——改坏了（把 PR 检出
改成 head、放开产物上传、手动 dispatch 也能发布 Release、把构建入口复制成第二份
命令）只有等到某次 PR 或发布才暴露。本文件把「单平台 Windows」「PR 保持集成语义」
「手动运行不发布」「签名/清单/安装器冒烟都在构建之后」「上传/发布的事件边界」
钉成断言。

**为什么不跑 YAML 解析做主口径**：`requirements.txt` 没有 PyYAML，把测试硬依赖
在它上面会让本文件在干净 CI 环境里直接 ImportError。主口径是**源码文本结构断言**
（块提取 + 位置比较），它不依赖任何第三方库，且能表达 YAML 解析拿不到的语义
（例如「这一步必须排在构建之前」）。PyYAML 在本地存在时**额外**跑一条语法/事件
键校验，并且必须处理裸 ``on:`` 被解析成布尔 ``True`` 的坑（见
``TestWorkflowYamlShape``）。

**为什么 `if:` 条件要按事件真值表求值**：「产物上传 / 发布 Release / 提交清单」
是语义契约，光断 `"refs/tags/" in step` 这类词面子串抓不到逻辑错——手动 dispatch
把 ref 选到 tag 时，若条件只看前缀就会绕过 `upload_artifact` 默认 false 直接上传
数百 MB。所以 `_eval_if` 把 `if:` 表达式按 GitHub 语义在本地求值，逐行跑真值表。

**范围**：只断言工作流与发行脚本的结构契约，不执行任何 CI、不联网、不碰远端。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
PR_TEST = WORKFLOWS / "pr-test.yml"
BUILD = WORKFLOWS / "build-windows.yml"
BUILD_SCRIPT = ROOT / "scripts" / "build_release.ps1"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _without_comments(text: str) -> str:
    """去掉整行注释后返回 YAML 本体（本仓库工作流的注释都是整行，无行内注释）。

    断言必须落在真正执行的 YAML 上：注释里出现 ``continue-on-error`` 这类字样
    （解释「本步没有它」）不该把门判红。
    """
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _block(text: str, marker: str) -> str:
    """取包含 ``marker`` 的那一行起、到缩进回到该行同级或更浅为止的 YAML 片段。

    缩进感知的块提取：比正则稳，也不引入 parser 依赖。空行与更深的行都算块内，
    同级或更浅的非空行即块结束（``# 注释`` 同缩进也按块结束处理）。
    """
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if marker in line)
    base = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for line in lines[start + 1:]:
        stripped = line.strip()
        if not stripped:
            out.append(line)
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= base:
            break
        out.append(line)
    return "\n".join(out)


def _step_block(text: str, name: str) -> str:
    """按 ``- name: <name>`` 取一个 workflow step 的原文（缩进感知）。"""
    return _block(text, f"- name: {name}")


def _if_condition(step: str) -> str:
    """取 step 块里 ``if:`` 的表达式原文（本仓库的 ``if:`` 都是单行）。"""
    lines = [line for line in step.splitlines() if line.strip().startswith("if:")]
    assert len(lines) == 1, f"每步应有且只有一条 if:，实得 {lines}"
    return lines[0].split("if:", 1)[1].strip()


class _GithubContext:
    """把嵌套 dict 包成 GitHub 表达式的属性访问上下文。

    与 GitHub 一致的取空语义：不存在的键返回一个空上下文（等价于 ``null``），
    它 ``== 'true'`` 恒为 False、布尔值为 False，所以 push 事件上没有
    ``github.event.inputs`` 时不会抛异常，也不会误判为已授权上传。
    真实存在的标量值（字符串）原样返回，不包装——否则拿不到 ``'push'`` 和 ref。
    """

    def __init__(self, data: dict):
        self._data = data

    def __getattr__(self, name: str):
        value = self._data.get(name)
        if isinstance(value, dict):
            return _GithubContext(value)
        return _GithubContext({}) if value is None else value

    def __bool__(self) -> bool:
        return bool(self._data)

    def __repr__(self) -> str:  # 便于断言失败时看清求值现场
        return f"null{self._data or ''}"


def _eval_expression(
    expression: str,
    *,
    event_name: str,
    ref: str,
    inputs: dict | None = None,
):
    """按 GitHub 表达式语义求值一条表达式，返回**求值结果本身**（不强制布尔）。

    只实现本仓库工作流用到的子集（``github.*`` 属性、``&&``/``||``/``==``、括号、
    ``startsWith``、``true``/``false``/``null`` 字面量）；工作流若改用别的东西，
    这里会以 NameError 炸出来而不是静默放行。**不联网、不执行任何 CI**。
    """
    source = expression.strip()
    assert "${{" not in source, f"此处按 GitHub 原生表达式求值，不应带 ${{{{ }}}}：{source}"
    source = source.replace("&&", " and ").replace("||", " or ")
    source = re.sub(r"\bstartsWith\(", "starts_with(", source)
    context = _GithubContext({
        "event_name": event_name,
        "ref": ref,
        "event": {"inputs": inputs or {}},
    })
    namespace = {
        "github": context,
        "true": True,
        "false": False,
        "null": None,
        # startsWith 只接受字符串：null 前缀判断恒 false（GitHub 同为 false）
        "starts_with": lambda value, prefix: isinstance(value, str) and value.startswith(prefix),
    }
    return eval(source, {"__builtins__": {}}, namespace)  # 只求值上面构造的固定子集


def _eval_if(expression: str, **kwargs) -> bool:
    """``_eval_expression`` 的布尔形态：一条 ``if:`` 是否成立。"""
    return bool(_eval_expression(expression, **kwargs))


def _run_text(step: str) -> str:
    """取 step 的 ``run:`` 命令原文（含 YAML 折叠/字面块的续行，拼成一行）。

    只取命令本体：step 的注释里也会出现 ``tests/xxx.py`` 这类字样，断言必须落在
    真正执行的那条命令上。
    """
    lines = step.splitlines()
    index = next(i for i, line in enumerate(lines) if line.strip().startswith("run:"))
    head_indent = len(lines[index]) - len(lines[index].lstrip())
    first = lines[index].split("run:", 1)[1].strip()
    body = [] if first in {">", ">-", ">+", "|", "|-", "|+"} else [first]
    for line in lines[index + 1:]:
        if not line.strip():
            continue
        if len(line) - len(line.lstrip()) <= head_indent:
            break
        body.append(line.strip())
    return " ".join(body)


def _load_shards():
    """载入 scripts/ci_shards.py（分片脚本的忽略清单是 PR 门禁的一致性来源）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_shards", ROOT / "scripts" / "ci_shards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------- pr-test


class TestPrTestWorkflow:
    """PR 门禁：Windows 单平台真实 runner + 手动对齐入口 + 元数据留痕。"""

    def test_runs_windows_only(self):
        text = _text(PR_TEST)
        assert "runs-on: windows-latest" in text
        assert "ubuntu-latest" not in text, "仓库只发行 Windows，不再跑 Linux 腿"
        assert "macos-latest" not in text, "仓库只发行 Windows，不再跑 macOS 腿"

    def test_keeps_pr_integration_trigger_and_main_push(self):
        text = _text(PR_TEST)
        # PR 集成语义（合并提交后才判红绿）+ master push 回归，不许为「同一 SHA」
        # 把 PR 触发删掉或换成 head 检出
        assert "pull_request:" in text
        assert "branches: [master]" in text, "仓库默认分支是 master，PR/push 门禁必须挂在它上面"
        assert "workflow_dispatch:" in text

    def test_has_manual_dispatch_with_source_ref(self):
        text = _text(PR_TEST)
        dispatch = _block(text, "workflow_dispatch:")
        assert "source_ref" in dispatch
        checkout = _step_block(text, "Checkout")
        assert "github.event.inputs.source_ref || github.sha" in checkout

    def test_pr_checkout_keeps_merge_commit_not_head(self):
        checkout = _step_block(_text(PR_TEST), "Checkout")
        # PR 事件下 github.sha = 合并提交（refs/pull/N/merge）：保留「集成后」语义
        assert "github.sha" in checkout
        assert "pull_request.head.sha" not in checkout, (
            "PR 门禁不得改成检出分支 head——那会丢掉 merge-ref 集成验证语义"
        )

    def test_records_resolved_sha_and_both_pr_refs(self):
        step = _step_block(_text(PR_TEST), "Record resolved source SHA")
        assert "git rev-parse HEAD" in step
        # PR 事件要同时记录 head 与合并提交两条 SHA（报告里可对账）
        assert "github.event.pull_request.head.sha" in step
        assert "github.sha" in step
        assert "GITHUB_STEP_SUMMARY" in step

    def test_records_dependency_and_node_versions(self):
        text = _text(PR_TEST)
        assert "pip freeze" in text
        assert "node --version" in text
        # Node 版本显式固定（bridge 冒烟依赖 node；runner 预装版本会漂移）
        node = _step_block(text, "Setup Node")
        assert "actions/setup-node" in node
        assert "node-version" in node

    def test_summary_steps_run_on_windows_bash(self):
        # Windows runner 的默认 shell 是 pwsh，`>> "$GITHUB_STEP_SUMMARY"` 在 pwsh
        # 下不成立：写摘要的步骤必须显式用 bash
        text = _text(PR_TEST)
        for name in ("Record resolved source SHA", "Record toolchain versions"):
            assert "shell: bash" in _step_block(text, name), name

    def test_no_retry_around_record_steps(self):
        # 元数据记录不许被 `||` 重跑蒙混（真实失败码必须冒泡）
        for name in ("Record resolved source SHA", "Record toolchain versions"):
            assert "||" not in _run_text(_step_block(_text(PR_TEST), name)), name

    def test_runs_ruff_and_bridge_smoke(self):
        text = _text(PR_TEST)
        assert _run_text(_step_block(text, "Lint (ruff)")).strip() == "ruff check ."
        bridge = _run_text(_step_block(text, "Bridge import smoke"))
        assert "integrations/dsh-pet-bridge/verify_import.mjs" in bridge

    def test_sets_utf8_env_for_windows_console(self):
        # Windows runner 控制台默认 cp1252：pytest / ci_shards 的中文输出会
        # UnicodeEncodeError（2026-12-27 CI 实测），必须在 job 级设 UTF-8 环境
        live = _without_comments(_text(PR_TEST))
        assert "PYTHONUTF8" in live
        assert "PYTHONIOENCODING" in live

    def test_main_suite_runs_shards_and_keeps_pipefail(self):
        step = _step_block(_text(PR_TEST), "Pytest (main suite, Windows shards)")
        run = _run_text(step)
        assert "python scripts/ci_shards.py" in run
        assert "id: main_suite" in step
        # tee 会把 pytest 的失败码吞掉：必须 pipefail
        assert "set -o pipefail" in step
        assert "shell: bash" in step

    def test_webm_lifecycle_step_covers_shard_ignores(self):
        # 分片脚本排除的 4 个文件必须由独立步骤显式跑，否则等于静默漏跑
        mod = _load_shards()
        step = _step_block(_text(PR_TEST), "Pytest (webm lifecycle)")
        run = _run_text(step)
        assert "python -m pytest" in run
        for path in mod.IGNORES:
            assert path in run, f"webm lifecycle 步骤缺 {path}"
            assert (ROOT / path).is_file(), f"{path} 不存在"
        assert len(mod.IGNORES) == 4 and len(set(mod.IGNORES)) == 4

    def test_shard_script_forces_utf8_stdio(self):
        # 分片脚本自己打印中文（shard 标题/失败提示）：Windows cp1252 管道下会崩，
        # 脚本自身也要兜一层 reconfigure（不只靠 workflow env）
        source = _text(ROOT / "scripts" / "ci_shards.py")
        assert "_ensure_utf8_stdio" in source
        assert 'reconfigure(encoding="utf-8"' in source

    def test_pr_gate_never_swallows_failures_or_uploads_artifacts(self):
        text = _without_comments(_text(PR_TEST))
        # 门禁全程不许有 continue-on-error；PR 门禁不构建、不上传、不发布
        assert "continue-on-error" not in text
        assert "upload-artifact" not in text, "PR 门禁不上传产物（打包上传归 build-windows.yml）"
        assert "build_release.ps1" not in text, "PR 门禁不跑发行构建"
        assert "action-gh-release" not in text, "PR 门禁不发布 Release"

    def test_crash_diagnostics_readback_is_the_last_step(self):
        # 面包屑回读必须留在最后一步：所有 pytest 步骤跑完才读得到「最后死在哪」
        names = re.findall(r"- name: (.+)", _text(PR_TEST))
        assert names[-1] == "Pytest crash diagnostics", names[-1]
        step = _step_block(_text(PR_TEST), "Pytest crash diagnostics")
        assert _if_condition(step) == "failure()"
        assert "tail -n 30" in step, "只回读末尾，不整篇进日志"
        # 回读的日志必须真的由主套件步骤写出来
        main_suite = _step_block(_text(PR_TEST), "Pytest (main suite, Windows shards)")
        assert "pytest-diagnostics.log" in main_suite
        assert "pytest-diagnostics.log" in step


# ----------------------------------------------------------------- build 结构


class TestBuildWorkflowStructure:
    """build-windows.yml：触发、环境钉死、素材缓存、单一构建入口。"""

    def test_triggers_on_version_tags_and_manual_dispatch(self):
        text = _text(BUILD)
        assert "tags: ['v*']" in text, "只有 v* tag 推送才触发发布构建"
        dispatch = _block(text, "workflow_dispatch:")
        assert "source_ref" in dispatch, "手动构建必须能指定要构建的 ref/SHA"
        switch = _block(text, "upload_artifact:")
        assert "default: false" in switch, "上传开关默认必须为 false"

    def test_runs_windows_only(self):
        text = _text(BUILD)
        assert "runs-on: windows-latest" in text
        assert "ubuntu-latest" not in text and "macos-latest" not in text

    def test_checkout_takes_manual_ref_but_keeps_event_default(self):
        checkout = _step_block(_text(BUILD), "Checkout")
        assert "github.event.inputs.source_ref || github.sha" in checkout
        # tag 推送仍检出该 tag 的提交（github.sha），既有发布行为不变
        assert "ref: " in checkout

    def test_pins_python_and_installs_build_requirements(self):
        text = _text(BUILD)
        setup = _step_block(text, "Setup Python")
        assert 'python-version: "3.12"' in setup, "构建 Python 版本必须钉死（与项目 .venv 一致）"
        install = _run_text(_step_block(text, "Install dependencies"))
        assert "-r requirements.txt" in install
        assert "-r requirements-build.txt" in install, "构建工具（PyInstaller）必须走锁定文件"

    def test_records_resolved_sha_and_toolchain(self):
        text = _text(BUILD)
        assert "git rev-parse HEAD" in text
        assert "GITHUB_STEP_SUMMARY" in text
        assert "pip freeze" in text
        assert "node --version" in text
        for name in ("Record resolved source SHA", "Record toolchain versions"):
            assert "shell: bash" in _step_block(text, name), name
            assert "||" not in _run_text(_step_block(text, name)), name

    def test_tag_is_checked_against_version_before_build(self):
        text = _text(BUILD)
        step = _step_block(text, "Check release tag matches version")
        assert "--check-tag" in _run_text(step)
        assert "refs/tags/" in _if_condition(step), "只有 tag ref 才校验 tag/版本一致"
        assert text.index("Check release tag matches version") < text.index("Build Windows release")

    def test_no_frameseq_prepare_or_cache_in_release_build(self):
        # 帧序列（frameseq，lossless webp ~1.4 GB）不进安装包：由设置页按
        # packs-index.json 分件下载。构建流程不再需要预转换/缓存素材。
        text = _without_comments(_text(BUILD))
        assert "prepare_frameseq_bundle" not in text
        assert "frameseq" not in text.lower()
        assert "actions/cache@" not in text

    def test_build_uses_release_orchestrator_with_signing_secrets(self):
        step = _step_block(_text(BUILD), "Build Windows release")
        run = _run_text(step)
        assert "scripts\\build_release.ps1" in run
        # 签名证书走 secrets 注入；缺失时 sign_windows.ps1 自行跳过（不阻塞 P0）
        for secret in ("DSH_SIGN_PFX_BASE64", "DSH_SIGN_PFX_PASSWORD", "DSH_SIGN_TIMESTAMP_URL"):
            assert f"secrets.{secret}" in step, secret
        # 工作流不复制构建命令：唯一构建入口是 build_release.ps1
        text = _without_comments(_text(BUILD))
        assert "build_onedir.ps1" not in text
        assert "PyInstaller" not in text

    def test_installer_is_available_before_build(self):
        text = _text(BUILD)
        step = _step_block(text, "Install Inno Setup")
        assert "ISCC" in step
        assert text.index("Install Inno Setup") < text.index("Build Windows release")

    def test_release_gate_runs_after_build_before_upload(self):
        text = _text(BUILD)
        run = _run_text(_step_block(text, "Release gate"))
        assert "release_gate.py" in run
        assert "dist-onedir/dsh-pet-voice-chat" in run
        assert "--smoke" in run
        assert (text.index("Build Windows release")
                < text.index("Release gate")
                < text.index("Upload artifact")
                < text.index("Publish Release"))

    def test_release_assets_cover_installer_portable_sums_manifest(self):
        text = _text(BUILD)
        expected = (
            "dsh-pet-voice-chat-setup.exe",
            "dsh-pet-voice-chat-portable.zip",
            "SHA256SUMS.txt",
            "update.json",
        )
        for step_name in ("Upload artifact", "Publish Release"):
            step = _step_block(text, step_name)
            for name in expected:
                assert name in step, f"{step_name} 缺资产 {name}"

    def test_upload_uses_upload_artifact_v4_and_fails_on_missing_files(self):
        step = _step_block(_text(BUILD), "Upload artifact")
        assert "actions/upload-artifact@v4" in step
        assert "if-no-files-found: error" in step

    def test_no_unsafe_uninstall_cleanup_smoke(self):
        # `--uninstall-cleanup` 会动 hooks/registry，不许当启动冒烟用
        for path in (PR_TEST, BUILD):
            assert "--uninstall-cleanup" not in _text(path), path.name

    def test_no_continue_on_error(self):
        for path in (PR_TEST, BUILD):
            assert "continue-on-error" not in _without_comments(_text(path)), path.name


# ------------------------------------------------- 产物上传 / Release 事件边界

# 事件输入真值表：(event_name, github.ref, workflow_dispatch inputs, 期望是否上传)
#
# 后两行是手动 dispatch 的运行 ref 选到一个已存在的 tag：此时 github.ref 满足
# `refs/tags/` 前缀，若条件只看前缀就会绕过 upload_artifact 默认 false 直接上传
# 数百 MB。故真值表必须含这两行，否则「词面子串齐全但逻辑仍错」照样绿。
UPLOAD_TRUTH_TABLE = [
    # tag 推送：始终上传（发布路径，未经手动开关）
    ("push", "refs/tags/v1.0.0", None, True),
    # 普通分支 push：不上传
    ("push", "refs/heads/master", None, False),
    # 手动 + 默认开关 false：不上传
    ("workflow_dispatch", "refs/heads/master", {"upload_artifact": "false"}, False),
    # 手动 + 显式打开：上传（任何 ref 都算，包括分支 ref）
    ("workflow_dispatch", "refs/heads/master", {"upload_artifact": "true"}, True),
    # 手动把运行 ref 选到 tag + 默认开关 false —— 不许上传
    ("workflow_dispatch", "refs/tags/v1.0.0", {"upload_artifact": "false"}, False),
    # 手动同一 ref + 显式打开 —— 允许上传（授权语义只由开关决定）
    ("workflow_dispatch", "refs/tags/v1.0.0", {"upload_artifact": "true"}, True),
]

# Release 事件真值表：只有 push + tag 才发布，手动任何 ref（含 tag）都不许发布
RELEASE_TRUTH_TABLE = [
    ("push", "refs/tags/v1.0.0", True),
    ("push", "refs/heads/master", False),
    ("workflow_dispatch", "refs/tags/v1.0.0", False),
    ("workflow_dispatch", "refs/heads/master", False),
]


class TestArtifactUploadBoundary:
    """产物上传的事件边界：按真值表对 `if:` 求值。"""

    def test_upload_condition_matches_event_truth_table(self):
        condition = _if_condition(_step_block(_text(BUILD), "Upload artifact"))
        for event_name, ref, inputs, expected in UPLOAD_TRUTH_TABLE:
            actual = _eval_if(condition, event_name=event_name, ref=ref, inputs=inputs)
            assert actual is expected, (
                f"event={event_name} ref={ref} inputs={inputs} "
                f"→ 上传={actual}，期望 {expected}；条件原文：{condition}"
            )


class TestReleaseBoundary:
    """发布边界：只有 push + tag 发布，手动在 tag ref 上跑也绝不发布。"""

    def test_release_condition_matches_event_truth_table(self):
        condition = _if_condition(_step_block(_text(BUILD), "Publish Release"))
        for event_name, ref, expected in RELEASE_TRUTH_TABLE:
            actual = _eval_if(condition, event_name=event_name, ref=ref)
            assert actual is expected, (
                f"event={event_name} ref={ref} → 发布={actual}，"
                f"期望 {expected}；条件原文：{condition}"
            )

    def test_update_json_commit_matches_release_boundary(self):
        # 提交清单回 master 与发布 Release 同边界：手动 dispatch 不得改 master
        condition = _if_condition(_step_block(_text(BUILD), "Commit update.json to master"))
        for event_name, ref, expected in RELEASE_TRUTH_TABLE:
            actual = _eval_if(condition, event_name=event_name, ref=ref)
            assert actual is expected, f"event={event_name} ref={ref} → 提交={actual}"
        run = _run_text(_step_block(_text(BUILD), "Commit update.json to master"))
        assert "update.json" in run
        assert "git push origin master" in run


# ------------------------------------------------------- 发行编排脚本（ps1）

# build_release.ps1 里各阶段的定位标记（顺序即发行顺序契约）
RELEASE_STAGES = [
    ("build", "build_onedir.ps1 -Variant release -SkipZip"),
    ("sign exe", "sign_windows.ps1 -Path $exe"),
    ("portable zip", "Compress-Archive"),
    ("installer", "packaging\\dsh-pet-voice-chat.iss"),
    ("sign installer", "sign_windows.ps1 -Path $setup"),
    ("installer smoke", "verify_installer.ps1"),
    ("manifest write", "'--write'"),
    ("manifest check", "scripts\\gen_update_manifest.py --check"),
]


class TestReleaseScripts:
    """scripts/build_release.ps1：阶段顺序与单一来源版本注入。"""

    def test_stage_order(self):
        text = _text(BUILD_SCRIPT)
        positions = []
        for label, marker in RELEASE_STAGES:
            assert marker in text, f"build_release.ps1 缺阶段 {label}（{marker}）"
            positions.append((label, text.index(marker)))
        ordered = [label for label, _pos in sorted(positions, key=lambda item: item[1])]
        assert ordered == [label for label, _ in RELEASE_STAGES], (
            f"发行阶段顺序被改坏：{ordered}（签名必须在打包/算哈希之前，清单在安装器之后）"
        )

    def test_version_comes_from_single_source(self):
        text = _text(BUILD_SCRIPT)
        assert "gen_version_info.py --print-version" in text
        # 安装器版本走 /D 注入，不读 .iss 里的硬编码默认值
        assert "/DMyAppVersion=$Version" in text

    def test_fails_fast_and_skips_zip_inside_build(self):
        text = _text(BUILD_SCRIPT)
        assert "$ErrorActionPreference = 'Stop'" in text
        # portable zip 必须在签完 exe 之后自己打，不能交给 build_onedir 提前打
        assert "-Variant release -SkipZip" in text

    def test_signing_script_is_optional_when_certificate_missing(self):
        sign = _text(ROOT / "scripts" / "sign_windows.ps1")
        assert "DSH_SIGN_PFX_BASE64" in sign
        assert "DSH_SIGN_PFX_PASSWORD" in sign
        assert "signtool" in sign.lower()
        # 无证书时跳过并 exit 0（P0 不阻塞未签名构建）
        assert "exit 0" in sign


class TestInstallerScriptDefaults:
    """packaging/dsh-pet-voice-chat.iss 的默认值就是正式发行名。"""

    def test_default_names_are_release_names(self):
        iss = _text(ROOT / "packaging" / "dsh-pet-voice-chat.iss")
        assert '#define MyAppShortName "dsh-pet-voice-chat"' in iss
        assert '#define MyAppExeName "dsh-pet-voice-chat.exe"' in iss
        assert '#define MyAppDir "..\\dist-onedir\\dsh-pet-voice-chat"' in iss
        assert "OutputBaseFilename={#MyAppShortName}-setup" in iss

    def test_silent_install_does_not_launch_app(self):
        iss = _text(ROOT / "packaging" / "dsh-pet-voice-chat.iss")
        postinstall = [line for line in iss.splitlines() if "postinstall" in line]
        assert postinstall, "安装器应有一条安装完成后的启动入口"
        assert all("skipifsilent" in line for line in postinstall), (
            "静默安装（CI 冒烟 / 在线更新）不得自动拉起应用"
        )


# ------------------------------------------------------------ YAML 语法（可选）


class TestWorkflowYamlShape:
    """本地有 PyYAML 时附带的语法/事件键校验（CI 无该依赖则跳过）。

    ``requirements.txt`` 没有 PyYAML——本类只作本地加固，不是主口径。
    """

    @staticmethod
    def _load(path: Path) -> dict:
        yaml = pytest.importorskip("yaml")
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    @staticmethod
    def _events(data: dict) -> dict:
        """取 ``on:`` 事件表；PyYAML 把裸 ``on`` 键解析成布尔 ``True``。"""
        events = data.get("on")
        if events is None:
            events = data.get(True)
        assert isinstance(events, dict), "on: 必须是事件表（裸 on 被解析成 True 也要能取到）"
        return events

    @pytest.mark.parametrize("path", [PR_TEST, BUILD], ids=lambda p: Path(p).name)
    def test_parses_and_declares_expected_events(self, path):
        data = self._load(path)
        events = self._events(data)
        assert "workflow_dispatch" in events
        assert "push" in events
        if path.name == "pr-test.yml":
            assert "pull_request" in events
        else:
            push = events["push"]
            assert push.get("tags") == ["v*"], "发布工作流只认 v* tag 推送"

    @pytest.mark.parametrize("path", [PR_TEST, BUILD], ids=lambda p: Path(p).name)
    def test_raw_on_key_is_not_quoted_away(self, path):
        # 源码里必须是 `on:`（不写成 "on": / 'on':）——后者是无效事件表
        text = _text(path)
        assert "\non:" in text or text.startswith("on:")

    def test_dispatch_inputs_are_typed(self):
        for path in [PR_TEST, BUILD]:
            dispatch = self._events(self._load(path))["workflow_dispatch"]
            inputs = dispatch.get("inputs") or {}
            for key, spec in inputs.items():
                assert spec.get("type") in {"string", "boolean"}, f"{path.name}:{key} 缺 type"
