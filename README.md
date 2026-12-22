# 剧坊 Studio（ShortDrama Studio）

**把开发者命令行 AI Skill 改造成非技术短剧团队可直接点按钮跑通的可视化生产流水线。**

面向短剧 / 漫剧内容团队的 **可视化 AI 生产工作台**（FastAPI + 确定性质量门禁 + HITL 扣费审批锁 + SHA-256 验包交付）：

> 一句话：**底层复用了 MIT 开源 `short-drama` 技能套件的确定性校验与打包引擎；我聚焦“最后一公里产品化交付”，把它改造成非技术编剧/导演点按钮就能跑通的 8 步可视化流水线，加上实时红绿灯质检门禁、防误扣费 SHA-256 审批锁和一键 SHA-256 验包。**

## 实拍界面预览（本机 LIVE 模式运行实景）

### 1. 8 步可视化流水线状态机 + 视觉设定与跨镜连戏锁卡片
![视觉设定与连戏锁工作台](docs/screenshots/01_visual_pipeline_assets.png)

### 2. 一键导出交付包 + SHA-256 完整性验包明细
![SHA-256 交付验包](docs/screenshots/02_delivery_sha256_verify.png)

---

## 为什么做这个项目？（FDE 真实业务痛点）

在真实短剧/漫剧/AIGC 内容团队落地 AI 时，有 4 个典型卡点：
1. **工具门槛高**：开源 Agent Skill 强大但依赖 IDE / 命令行敲指令，编剧、分镜师和制片人根本用不起来。
2. **长链路极易断档**：从剧本 → 视觉设定 → 分镜 → 图片提示词 → 视频提示词跨 5 份文档，人工或 AI 稍微改错一个 `IMG-*`/`SHOT-*` 编号或时长，下游就会出废片。
3. **一键生图/生视频极易误烧钱**：多模态接口动辄几百上千元，没有“算账预览 + 制片人审批 + 防改稿偷跑”门禁，一线误点或改稿后拿旧审批重跑就会造成直接资金损失。
4. **交付缺审计与防篡改**：给剪辑或外部甲方交付时，常夹带临时目录、草稿或密钥文件，缺乏完整性校验。

---

## 核心能力（6 大工程模块）

| 模块 | 实现文件 | 核心工程价值 |
| :--- | :--- | :--- |
| **8 步可视化状态机工作台** | `web/index.html` + `app/main.py` | Apple 浅色磨砂风单文件控制台：支持新建短剧、按阶段点按钮 AI 生成/重写、**结构化卡片视图 vs Markdown 原文编辑**一键切换，非技术编剧零学习成本 |
| **开源底座确定性桥接** | `app/skill_bridge.py` + `vendor/short_drama/` | 封装 MIT 开源 `project_tool.py` / `creator_markdown_check.py` / `creator_views.py`，实现安全路径隔离（防穿越）、多文档结构化解析与实时红绿灯诊断 |
| **实时硬/软质量门禁红绿灯** | `app/skill_bridge.py` | 自动拦截悬空跨文档 ID、时长算术不符、非法参考图路径等硬阻断 `ERROR`；报错项支持一键跳转到对应文档定位修复，**存在任意 ERROR 时锁死下游扣费建单** |
| **多模态扣费前审批门禁（HITL Cost Gate）** | `app/hitl_cost_gate.py` | ① 自动拆解 `IMG-*`/`SHOT-*`/`MOTION-*` 逐项算账并生成 **SHA-256 提示词内容指纹**；② **编剧/导演点批准返回 403**，仅制片人可批且 **409 防重**；③ **批准后若有人改了哪怕 1 个字的提示词，执行前复核指纹漂移直接 409 拦截并自动作废旧审批** |
| **真模型 Live + 离线降级执行器** | `app/llm_stage_runner.py` | 统一 OpenAI 兼容协议（支持 DeepSeek / 通义 / 豆包热切），400/402/403 不傻等重试、空回复拦截、网络异常优雅降级离线模板 |
| **一键交付打包与 SHA-256 验包** | `app/skill_bridge.py` | 调用 `project_tool.py export --manifest` 与 `verify`，自动剥离 `.short-drama/` 与凭据，生成 `manifest.json` + `checksums.sha256` 并在界面逐文件公示 |

---

## 快速开始（Windows / macOS / Linux，需要 Python 3.10+）

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # 默认 LLM_MODE=mock，零成本开箱体验
uvicorn app.main:app --port 8001
# 打开 http://127.0.0.1:8001   ← 剧坊 Studio 控制台（预置 45s 6 镜头样片《潮汐当铺》EP001）
```

运行自动化测试套件（**30 项 pytest 单测**，含 20 项两轮红队审查回归测试，共修复 24 个真实问题，详见 [docs/RED_TEAM_AUDIT.md](docs/RED_TEAM_AUDIT.md)）：

```bash
pytest -q
```

接真实大模型（DeepSeek / 通义千问 / 豆包 / 本地 OpenAI 兼容网关）：在 `.env` 配置 `LLM_MODE=live`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`，网页右上角自动切换为 `LIVE` 标识，也可在每个环节单次切换「离线极速模板 / 真实大模型 Live」。

---

## 90 秒快速体验路线

1. **看样片**：打开首页预置的闽南悬疑短剧《潮汐当铺》EP001（6 镜 45 秒），在「01 剧本 → 02 视觉设定（含连戏锁）→ 03 分镜」切**结构化卡片**，展示非技术编剧看到的清爽界面。
2. **测红绿灯拦截**：在「03 分镜」点右上角 **「🧪 演练门禁拦截（模拟写错 ID）」** → 左侧立刻变红、质量门禁精准标出悬空 ID、同时「07 扣费审批台」直接灰显锁死建单 → 点「AI 重写」一键恢复绿灯。
3. **测 403 越权 + SHA-256 防改稿误扣费**：在「07 扣费审批台」生成 15 项预算预览单（¥30.15）→ 用【编剧/导演】点批准触发 **403 拦截** → 切【制片人】批准 → 去改 1 个字视频提示词再点执行，触发 **409 SHA-256 指纹漂移防误扣费拦截**！
4. **出片 + SHA-256 验包**：重新建单 → 制片人批准 → 执行产出 15 张受控预览资产卡片 → 切「08 交付验包」一键导出并通过 SHA-256 完整性验包。

---

## 开源复用与诚实边界声明

- **开源复用**：本项目 `vendor/short_drama/` 目录诚实复用并内置了 MIT 开源 `short-drama` 技能套件的确定性脚本（`project_tool.py`、`creator_markdown_check.py`、`creator_views.py`），详见 [docs/THIRD_PARTY_NOTICE.md](docs/THIRD_PARTY_NOTICE.md)。
- **演示边界**：
  1. 角色切换当前通过 `X-User-Role` 请求头演示，生产上线需接入飞书/企微 SSO 或 JWT；
  2. 多模态生图/生视频当前默认采用本地安全模拟适配器（产出受控 SVG 预览资产并落盘参与 SHA-256 验包），生产环境通过外置 Provider Adapter 对接即梦 / 可灵 / Runway 并从环境变量隔离密钥。
