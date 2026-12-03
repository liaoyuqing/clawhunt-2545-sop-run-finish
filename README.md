# SOP 实例完成、取消与业务时间线回写（S3-SOP-014）

工单 2545 · 会员空间平台 · Stage iii / SOP 引擎与工作台。

本仓库实现 SOP 实例的三块收尾能力：

1. **收尾**：所有待办处于 `done` 或 `skipped` 时实例置为 `completed`，并把 metrics 写入 `sop_run.metrics`。
2. **取消**：主管手动取消（原因必填）与事件取消（模板 `cancel_on` 列表命中即取消）；取消时未完成待办全部置 `cancelled`，并通知执行人。
3. **时间线回写**：启动 / 完成 / 取消三个时点各向业务对象时间线写一条互动记录（CRM 接口桩）。

技术栈：Python 3.11 / FastAPI 0.115.6 / SQLAlchemy 2.0.36 / Alembic 1.14.0 / PostgreSQL 16。

## 1. 目录结构

```
app/
  config.py                 必填配置读取（缺失即 ConfigError，进程拒绝启动）
  database.py               引擎与会话工厂
  models.py                 sop_template / sop_run / sop_step_state / timeline_entry / sop_event_receipt
  errors.py                 领域异常与机器码
  api.py                    HTTP 接口层
  events.py                 事件取消分发（含幂等闸门与 HMAC 签名校验）
  main.py                   应用装配
  services/
    finish.py               收尾 + metrics 计算
    cancel.py               手动 / 事件取消
    runs.py                 实例启动、待办状态机
  integrations/
    crm.py                  CRM 时间线端口 + 内存桩 + 落库实现
    notifier.py             通知端口 + 内存桩
alembic/versions/0001_sop_run_finish_baseline.py   建表 + CHECK 约束
scripts/ac_probe.py        独立探针：一次跑完四条 AC 并输出 JSON
tests/                     pytest 用例（db 标记 = 连真库，notdb = 纯逻辑）
docs/checks/               真实运行日志
```

## 2. 配置（必填、无默认值）

| 变量 | 说明 |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy 连接串，必填。迁移与运行时都只从这里读。 |
| `TEST_DATABASE_URL` | 连库用例使用的地址，必填且**库名必须以 `_test` 结尾**。 |
| `SOP_SIGNING_KEY` | 事件签名密钥，必填。缺失时进程以 `ConfigError` 拒绝启动。 |

仓库不含 `.env` 实体文件，只有 `.env.example` 模板。

## 3. 安装与运行

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:5432/clawhunt2545"
export TEST_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:5432/clawhunt2545_test"
export SOP_SIGNING_KEY="<至少 32 位随机串>"

alembic upgrade head             # 建表
alembic check                    # 迁移与模型无漂移
python -m app                    # 启动服务（默认回环地址，端口 8099，可用 SOP_BIND_HOST / SOP_BIND_PORT 覆盖）
```

预期输出（迁移）：

```
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_sop_run_finish_baseline, ...
```

## 4. 测试

```bash
# 全部用例（连真实 PostgreSQL 16）
python -m pytest -q

# 不连数据库的纯逻辑子集
python -m pytest -m "not db" -q

# 独立探针：一次跑完四条 AC 并输出 JSON
python scripts/ac_probe.py
```

`pytest.ini` 注册了 `db` 与 `notdb` 两个 marker；连库用例带 `db` 标记，
`pytest -m "not db"` 会把它们全部 deselect（本次实测 deselect 34 条）。

破坏性守卫在 `tests/conftest.py:_assert_test_database`：库名不以 `_test` 结尾直接 raise，
不提供任何默认值，避免误伤非测试库。

## 5. 状态机

```
run : running ──(所有待办 done/skipped)──> completed
      running ──(手动取消 / 事件取消)────> cancelled

step: pending ──> in_progress ──> done
                         └───────> skipped
      pending / in_progress ──(实例取消)──> cancelled
```

- 已终态（`completed` / `cancelled`）的实例再取消 → **409**。
- 已完成实例的待办不能再改 → **409**。
- 非法待办流转（如 `pending` 直接跳 `done`）→ **409**。
- 手动取消 `reason` 缺失或空白 → **422**（`sop_run.reason_required`）。

## 6. metrics 口径

| 字段 | 口径 |
| --- | --- |
| `total_duration_seconds` | `completed_at − started_at`，秒，保留 3 位小数 |
| `per_step[].seconds` | `finished_at − started_at`；**被跳过的步骤取 `null`**（跳过没有执行时长） |
| `skipped_count` | `status = skipped` 的步骤数 |
| `overdue_count` | `due_at` 已过（早于 `completed_at`）且未在 `due_at` 前完成的步骤数 |
| `escalation_count` | `escalated_at` 非空的步骤行数 |

## 7. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/sop/runs/{run_id}/cancel` | 手动取消，body `{"reason": "..."}`；空白 → 422 |
| POST | `/api/sop/runs/{run_id}/steps/{step_id}/transition` | 待办流转，body `{"status": "in_progress"}` |
| POST | `/api/sop/runs/{run_id}/steps/{step_id}/escalate` | 标记升级 |
| POST | `/api/sop/events` | 事件分发，body 含 `event_id` / `event_type` / `run_id` / `signature` |
| GET | `/api/sop/runs/{run_id}` | 查看实例、待办与 metrics |

## 8. 事件取消与幂等

模板 `cancel_on` 列表（例如 `["event.cancelled", "membership.terminated"]`）命中即取消实例。
幂等由 `sop_event_receipt` 表的 `uq_sop_event_receipt_org_event` 唯一约束保证：
同一 `(org_id, event_id)` 重复投递时第二次返回 `outcome=duplicate`，
不改实例状态、不写第二条时间线、不重复通知。

## 9. 对接点与依赖

- 依赖 **S2-CRM（CRM 核心对象）**：时间线写入抽象为 `TimelinePort` 协议，
  默认实现 `InMemoryTimelinePort`（内存桩，便于断言条数与类型）；
  `DatabaseTimelinePort` 为落库实现，联调时把 `app.state.timeline` 换成它即可。
- 通知同理：`NotifierPort` 协议 + `InMemoryNotifier` 桩。
- 未引入任何向境外发送数据的第三方 SDK。

## 10. 证据

`docs/checks/` 下是真实运行输出：

| 文件 | 内容 |
| --- | --- |
| `pytest-full.log` | 真 PostgreSQL 16 全量用例 |
| `pytest-nodb.log` | `pytest -m "not db"` 子集 |
| `alembic-upgrade.log` | 迁移执行 |
| `alembic-check.log` | 迁移与模型无漂移 |
| `alembic-downgrade-upgrade.log` | 回滚再升级 |
| `ac-probe.log` | 独立探针输出 JSON |
| `reverse-control.log` | 反向对照：故意改坏 → 变红 → 还原 → 全绿 |

