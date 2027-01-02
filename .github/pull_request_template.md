## 改动说明

- 改动目标与背景：
- 主要变更范围（单 PR 只做单一主题，避免混合无关重构）：

## 类型

- [ ] Bug 修复（`fix`）
- [ ] 新功能 / 体验优化（`feat`）
- [ ] 工程化 / CI / 文档（`chore` / `docs`）

## 自动化验证（合入前必过）

- [ ] `ruff check .` 零告警
- [ ] `node integrations/dsh-pet-bridge/verify_import.mjs` 通过
- [ ] 本地受影响测试与新增回归测试通过
- [ ] GitHub Actions `PR Test` 全绿

## 涉及界面 / 插件 / 发布时必过

- [ ] 已核对 [docs/SETTINGS-CHANGE-GATES.md](docs/SETTINGS-CHANGE-GATES.md) / [docs/DESIGN-SPEC.html](docs/DESIGN-SPEC.html)
- [ ] 若改动插件契约或安装包：已同步递增版本号（遵循不可变发布产物原则）
- [ ] 已按 [docs/RELEASE_SMOKE_CHECKLIST.md](docs/RELEASE_SMOKE_CHECKLIST.md) 完成真机冒烟核对
