# 项目协作约定（AI 助手必读）

## 交互偏好（强制，不要等用户提醒）

- **任何需要用户决策的地方，必须用选择器给出选项，不要用纯文字提问。** 即调用 `ask_user_question`：
  - 每个问题给 2–6 个可点选项，不要开放式提问；
  - 推荐项放第一个，标签追加 `(Recommended)`，并在 description 里一句话说清取舍；
  - 同一轮可一次问多个问题（相互独立时批量给），不要一次只问一个；
  - 选项要具体、可执行（已经查清事实后，给出「A 方案 / B 方案」而不是「你想怎么做」）。
- 只有一种情况可以不问：用户已明确授权"直接做"。其余情况先给选项。

## Python 环境（重要，勿搞错）

- 项目专用环境：`D:\AI\ACD\envs\llmXM`（Python 3.11，含 fastembed/pytest/python-docx 等全部依赖）。
- 运行后端测试/脚本一律用它，不要用系统 Python或其它 venv：
  - `"D:\AI\ACD\envs\llmXM\python.exe" -m pytest tests/ --basetemp=.pytest-tmp`
  - `"D:\AI\ACD\envs\llmXM\python.exe" -m ruff check .`
- 测试依赖真实 MySQL/Redis 时，连不上会自动 skip；需要完整功能时用 docker compose 起基础设施。

## 其它要点

- 前端目录 `frontend/`；mock API：`node dev-mock.mjs`（默认 8000，本机被占时 `MOCK_PORT=8001` + `VITE_API_TARGET=http://127.0.0.1:8001 npm run dev`）。
- 项目有 git 仓库（`main` 分支，2026-10-08 实测确认且持续提交中）——删除文件仍优先用 git 找回，但重构时依旧优先编辑而非整文件重写。
- **数据库 schema 变更一律走 Alembic**（权威入口 `migrations/`，2026-10-08 PR-0a 起）：
  - 新库/升级：`python -m alembic upgrade head`（docker api 容器启动时自动执行）
  - 生成迁移：`python -m alembic revision --autogenerate -m "描述"`（对开发库）
  - 漂移校验（模型改了忘写迁移会红）：`python scripts/maintenance/schema_drift_check.py`
  - 加外键类迁移的前置与验证（PR-7）：`python scripts/maintenance/orphan_cleanup.py`（默认只读扫描，`--apply` 清孤儿行并落 `data/audits/`）→ 迁移 → `python scripts/maintenance/fk_loop_check.py`（临时库 upgrade→downgrade→upgrade + 真插数据抽查）；外键图三方一致（迁移 FKS / 清洗脚本 FK_SPECS / ORM ForeignKey）由 `tests/unit/test_fk_specs.py` 机械校验
  - 历史 `docker/init-scripts/init_mysql.sql` 与 `scripts/migrate/*.py` 均已废弃，勿再使用。
- staging 环境（PR 合入后先冒烟，演示环境只在演示前定点同步）：
  - 初始化：`python scripts/deploy/init_staging.py`（幂等；端口 3308/8001/8081）
  - 冒烟：`python scripts/demo/smoke_staging.py`（四断言，失败退出码 1）
