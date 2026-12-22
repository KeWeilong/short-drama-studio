# 剧坊 Studio — 系统架构与 CLI 产品化改造规范

## 一、从“开发者 CLI Skill”到“业务团队 Web 生产台”的改造链路

```mermaid
flowchart LR
    CLI["原始 MIT short-drama CLI<br/>仅限开发者 IDE/终端敲命令<br/>无状态机 / 无角色审批 / 无网页闭环"]
    --> WRAP["app/skill_bridge.py<br/>安全路径沙盒 + 进程内校验桥接<br/>解析 ERROR/WARNING + 结构化卡片"]
    WRAP --> UI["web/index.html (Apple 极简风)<br/>8 步状态机 · 卡片/原文双视图 · 红绿灯定位"]
    UI --> LLM["app/llm_stage_runner.py<br/>分阶段 OpenAI 兼容生成 + 安全降级"]
    UI --> GATE["app/hitl_cost_gate.py (SQLite)<br/>硬门禁前置 + 预算预览 + 403/409 + SHA-256 防篡改锁"]
    GATE --> EXP["project_tool.py export & verify<br/>自动剥离密钥目录 + SHA-256 交付验包"]
```

## 二、极简 5 文件后端代码地图

| 文件 | 核心职责 |
| :--- | :--- |
| `app/config.py` | 读取 `.env`、定义 5 份核心文档顺序、单价配置（图片 ¥0.60/张、视频 ¥0.55/秒）与角色定义 |
| `app/skill_bridge.py` | 严控 `project_id`/`episode_id`/`doc_name`（防路径穿越、Windows 保留名）；调用 vendored `project_tool.py`、`creator_markdown_check.py`、`creator_views.py` 完成建项、结构化读取、红绿灯归因与 SHA-256 导出验包；文档原子写盘 + 自动留档上一版（可一键恢复） |
| `app/llm_stage_runner.py` | 统一 OpenAI 兼容协议生成 5 文档 + 审稿报告；内置 0-ERROR 离线模板兜底（离线审稿由真实解析结果实算）；实时计算耗时与 Token 成本 |
| `app/hitl_cost_gate.py` | SQLite 持久化批次审批与审计台账；提取 `IMG-*`/`SHOT-*`/`MOTION-*` 计算预算与 SHA-256 内容指纹；强制 0-ERROR 前置、403 越权、409 防重、原子 CAS 防并发重复扣费，以及**执行前二次校验指纹与全量门禁** |
| `app/main.py` | FastAPI 路由（同源部署，不开启 CORS）、预置样片《潮汐当铺》EP001 初始化、受控媒体静态服务与演示重置 |

## 三、核心 REST API 契约

- `GET /api/projects` / `POST /api/projects`：查询与初始化短剧项目（调用 `project_tool.py init` + `configure`）
- `GET /api/projects/{pid}/episodes/{eid}`：返回 8 步状态机、5 份原文、结构化解析对象与实时质量门禁
- `PUT /api/projects/{pid}/episodes/{eid}/docs/{doc}`：保存编辑后的 Markdown 并立刻触发确定性复检
- `POST /api/projects/{pid}/episodes/{eid}/generate/{stage}`：运行单环节 AI 生成（`auto` / `mock` / `live`）
- `POST /api/projects/{pid}/episodes/{eid}/batches/prepare`：硬门禁 0-ERROR 校验后，算账并生成带 SHA-256 指纹的扣费预览单
- `POST /api/batches/{bid}/decision`：制片人审批/驳回（非制片人 `403`、重复或指纹失效 `409`）
- `POST /api/batches/{bid}/execute`：执行前强制复核实时 SHA-256 指纹（改稿漂移直接 `409` 作废），通过后产出受控预览资产并入账
- `POST /api/projects/{pid}/episodes/{eid}/export`：导出干净交付包并执行 `verify` SHA-256 校验
- `GET /api/audit`：汇总 LLM 生成费、多模态出片费、防误扣费拦截次数与全链路操作日志
