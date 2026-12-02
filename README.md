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

## 按箱收料（开箱签收 / 签收回执）

土样采集已有逐件送检，实验室侧新增独立的“按箱收料”入口：
前端导航「按箱收料」（`/receiving`，`frontend/src/views/ReceivingView.vue`），
后端领域逻辑在 `backend/app/services/box_receiving.py`，专用路由在
`backend/app/routers/receiving.py`（前缀 `/api/receiving`），并以
`box_receiving` 模块 key 注册进通用资源路由与运营概览。

核心流程（种子数据即 C18 场景：箱 C18 含 S1/S2/S3，S1、S2 标签与登记相符，
S3 标签写 `8米` 而采样记录为 `6米`；并配有 S1/S2/S3 的 `soil_sample`、
`lab_test` 记录和一台有效标定设备）：

1. `POST /api/receiving/boxes/{box_code}/signoff`：按装箱清单批量开箱签收。
   服务端逐件比对标签深度与采样记录深度：相符 → `accepted` 进入回执实际接收范围；
   不符 → `pending` 并保留 `{label_depth, record_depth}` 差异快照与等待原因
   （`own_label` 本件标签疑问 / `box_cohort` 随箱一起等待）。
   请求体带 `request_id` 作为幂等键；同一签收重复送达只返回同一回执
   （`replayed: true`，`receipt_no` 不变），不产生第二个有效回执。
2. `GET /api/receiving/requests/{request_id}`：连接中断后按请求号查询处理结果与实际范围。
3. `GET /api/receiving/receipts/{receipt_no}`：实验员查原签收回执，
   以 `accepted_sample_ids` 为唯一可领用范围。
4. `POST /api/receiving/receipts/{receipt_no}/claim`：按回执实际范围领用；
   请求范围外样品（如尚待补签的 S3）返回 `ok:false / claim_out_of_receipt_scope`。
5. `POST /api/receiving/boxes/{box_code}/supplements`：取样组补交标签确认凭据，
   凭据与最初 8 米/6 米差异快照一并留痕；若与原请求重投并发，重放响应记录
   `supplement_vs_redelivery` 冲突及处置，凭据不丢、回执范围不改写。
6. `POST /api/receiving/boxes/{box_code}/resign`：补交后回到**原箱**对 S3 补签
   （补签请求同样幂等）；无凭据的差异样品禁止补签。补签只扩展原回执范围并追加
   `amendments`，不为 S1/S2 等已受理样品重新签收，也不新增批次回执。
7. 试验资格闸门：`LabTestService` 的「开始试验」与
   `POST /api/receiving/start-test` 都调用 `receiving_gate_for_sample`——
   凡列入收料箱的样品，必须在回执当前 `accepted_sample_ids` 内才能开始试验；
   补签前 S3 的 S3 试验申请被拦截并返回具体等待原因，补签通过后放行。
8. `GET /api/receiving/boxes/{box_code}` 与 `GET /api/receiving/audit?box_code=`
   返回装箱行、回执（含补签/领用/冲突）、补交凭据和完整事件时间线。

端到端核验脚本（仅标准库，需先启动后端）：

```bash
cd backend
WORKBENCH_DB=/tmp/c18-demo.sqlite3 .venv/bin/uvicorn app.main:app --port 8011 &
python3 scripts/verify_c18_scenario.py http://127.0.0.1:8011
```

脚本按叙述顺序驱动 76 项断言，覆盖断连恢复、幂等重投、冲突处置、
S3 差异与补交留痕、范围外领用拒绝、补签前后试验资格变化等全部不变量。

> 路由说明：通用详情/动作路径使用 `/{module}/{entry_id:int}` 转换器，
> 非数字的专用路径（如 `/api/receiving/boxes`、`/api/equipment/readiness`）
> 不会再被 `/{module}/{entry_id}` 抢先匹配而返回 422。
