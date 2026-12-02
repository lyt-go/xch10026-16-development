# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 班组交接（第 12 回次 14m / 13.5m 更正场景）

在 18 个通用模块之外，新增「班组交接台」(`frontend/src/views/HandoverView.vue`，路由 `/handover`)
与交接领域服务 `app/services/handover.py`、场景数据 `app/handover_seed.py`、专用路由
`app/routers/handover.py`，把「原班导出交接包 → 接班按原交接号登记实收 → 原班补报核准 →
地层复核按回执/补报采用」做成可复查、可恢复、幂等的闭环。

内置场景（全新数据库自动播种）：钻孔 `ZK-01` 第 1~11 回次已审阅归档（合计 18.4m，冻结不可覆盖）；
交接包 `HJ-ZK01-20261202-01` 含第 12 回次 `14.0m` 交接文件 `F-ZK01-R12-140`，文件已完整送达
接班台并有查看/下载事件，但**尚无正式接件**；原班补报 `SUP-ZK01-R12-01` 把进尺更正为
`13.5m` 并附迟到异常说明，状态为「已受理 / 待核清」；地层记录 `STRA-ZK01-R12` 待复核。

关键不变量与接口（完整清单见 `GET /api/handover/guide`，OpenAPI 见 `/docs`）：

| 用例 | 接口 | 规则 |
| --- | --- | --- |
| 交接台全量状态与累计对照 | `GET /api/handover/state`、`GET /api/handover/cumulative` | 接件簿/台账/复核采用/归档冻结多口径对照 |
| 原班导出交接包 | `POST /api/handover/packages`、`GET /api/handover/packages/{原交接号}` | 新包生成新文件编号；禁止借用已收件文件（`file_already_received`）；同回次禁止重复开包 |
| 下载交接文件 | `GET /api/handover/packages/{hno}/download?round_no=12` | 按原号可重复取回同一次交接；下载/查看只记事件，**不等于签收** |
| 登记回次实收 | `POST /api/handover/receipts` | 自然键 `(原交接号,回次)` 唯一；支持 `idempotency_key`；重复提交返回原回执（`duplicated:true`），累计只计一次；`mode:"suspend"` 可挂起等待 13.5 核清 |
| 实收单/按原号找回 | `GET /api/handover/receipts/{回执号}`、`GET /api/handover/receipts/by-handover/{hno}?round_no=12` | 核对 14m、签收时间、实际经办人、是否含迟到异常 |
| 领用核对 | `GET /api/handover/eligibility/{hno}/{round}` | 补报待核清时可按 14m 受理并注明异常未计入，或挂起 |
| 挂起后核清确认 | `POST /api/handover/receipts/{回执号}/confirm` | 同一回执/同一台账行改为 13.5m，不新增接件 |
| 原班补报 | `POST /api/handover/supplements`、`.../accept`、`.../verify`、`.../reject` | 核准后 `verified_depth_m=13.5`；只关联第 12 回次，不覆盖已归档回次 |
| 地层复核提交 | `POST /api/handover/stratum-reviews` | `source=receipt` 从关联回执取实际进尺（状态一：采用旧 14m）；`source=supplement` 仅在补报已核清且无有效回执时采用 13.5m 首次采用（状态二：下载不算签）；`auto` 自动选择；幂等键防重复 |
| 日志详情关联 | `GET /api/handover/drilling-logs/{log_id}/links`、`GET /api/drilling_log/{id}` | 关联原班补报、交接包、本次接件、复核记录 |
| 重置场景 | `POST /api/handover/reset` | 恢复内置第 12 回次初始状态，便于分别走两个提交状态 |

核验脚本（标准库，无需额外依赖）：

```bash
cd backend && ./run.sh            # 另开终端
python3 /workspace/scripts/verify_handover.py http://127.0.0.1:8000
```

脚本覆盖 A（签收 14m→回执复核→核准 13.5）、B（仅下载→核清 13.5→补报首次采用）、
C（挂起→核清→同一回执确认→复核）、D（禁止借用/重复开包/开包幂等）、E（通用路由与动作分派）。

