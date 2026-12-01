# 共日 · 社区光伏表计发电份额核算

丹台里社区两栋楼共享东屋顶发电支路。4 名维护和归集人员以前用表格抄每日累计表，再把总量乘以居民协议比例。换表时新旧累计值常被直接相减，断网小时容易按零发电入表，份额的小数取整还会让分户数之和偏离总表。这项后台把换装凭据及分段表计、缺段重建、按成员分配连接起来。输入是模拟辐照、相邻独立支路电量和现场表计凭据，输出是可交社区复核的电量归集记录。

## 快速启动

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18434/health
```

HTTP 网关在 `http://127.0.0.1:18434`，API 直连端口是 `19434`，数据库端口是 `17934`。端口绑定本机回环。接口请求格式可从 `GET /openapi.json` 获取。

| 账号 | 演示口令 | 权限 |
|---|---|---|
| `admin` | `admin-wangxu-demo` | 登记支路、开启归集期、核签换装双读数、维护协议、封存份额 |
| `operator` | `operator-wangxu-demo` | 编排换表、记录整点计量和遥测缺段、派发重建 |
| `viewer` | `viewer-wangxu-demo` | 核对支路、计量、换表凭据、分户汇总和模型证据 |

向 `POST /auth/login` 提交用户名和口令。例如 `{"username":"operator","password":"operator-wangxu-demo"}`。后续请求使用响应的 `access_token` 作为 Bearer 凭据。

## 值班剧本

1. 8 月 3 日 12:00 UTC，从 `GET /branches` 确认东屋顶 `ROOF-EAST` 采用社区活动中心已独立计量的 `ROOF-REF` 作为参照。种子提供 8 月 1 日单期的 16 个整点样本，其中一条带故意插入的旧计量脉冲。
2. 归集主管为 `ROOF-EAST` 在 `POST /periods` 开启 `EAST-AUG03` 的四小时归集期。期内首台表是 `EM-100`。值班员录入第 0 小时的 70,001 Wh 期始和 71,002 Wh 期末累计值。
3. 13:00 值班员为第 1 小时预约新表 `EM-205`。主管按工单 `WA-EAST-27` 手核旧表末读 71,153 Wh 和新表初读 3,000 Wh。凭据未签时，系统拒绝登记该小时和封账。
4. 14:00 第 1 小时的旧表段记为 71,002 至 71,153 Wh，新表段记为 3,000 至 3,450 Wh，共计 601 Wh。第 2 小时由新表从 3,450 到 3,784 Wh。
5. 第 3 小时发生遥测中断。值班员登记主表计数缺失，附 350 W/m² 辐照量和参照支路 600 Wh 的同步读数。模型从同支路此前的直射历史及参照馈线拟合该小时约 2,520 Wh。
6. 主管按签署协议分别录入住户 `MEM-A`、`MEM-B`、`MEM-C` 的 3,333、3,333、3,334 基点。协议合计低于 10,000 基点时不能归集。
7. 主管在 `POST /periods/EAST-AUG03/close` 封存。值班员从 `GET /periods/EAST-AUG03/allocations` 查总发电量、估计部分、实测衔接量和分户 Wh，复核分户之和等于总量。
8. 后续一期的中间缺测段若有同一台表仍连续的前后累计值，封存以实测边界差额归集，并保留此前模型估计供复盘。该部分会单列在 `meter_bridges`。

## 计算口径

- 归集期按 UTC 整点识别，小时以零开始编号。小时毛发电量用累计 Wh 的相邻差分，换装小时分别计算旧表剩余发电与新表已发电再相加。连续实测小时使用同一台表的相邻累计值必须相等。
- 仅用早于缺段时点、同一支路、同一光照分层、常规表计实测小时训练。光照分层为直射或散射。输入为辐照量及独立参照支路的 Wh，通过标准化后用 Huber 线性回归，使离群计量对拟合影响减小。最低 8 个观测训练点，每个特征至少有三个不同值，超出有效训练范围的请求需要补录数据。预测按支路上限截断并四舍五入至整数 Wh。模型输出包括样本数、数据摘要及训练绝对误差中位数。
- 有可核实的同表实测边界时，缺段总量以终始累计值之差为准。若只有模型估计，则分户汇总采用估计值，回执明确列出该部分。超过设备容量或累积表倒退时不能封存。零累计差额的同表“桥”不含实测电量，对应缺段仍保留模型估计。
- 分配使用最大余数法。先为每份 10,000 基点分母的整数精确配额取整到 Wh，余下的 Wh 按余数从大至小发放，同余数按成员编号排序。统计只包括模拟发电电量。

## 参照表失准处置

参照支路的读数可登记一段 UTC 失准窗口（`POST /reference-blackouts`，整点边界）。系统为每条缺段估算保存其目标小时与全部训练小时依据（`gap_estimate_sources`），据此执行：

1. 共用该参照表、且仍在收集期的估算，只要目标或训练依据触及失准窗口，立即置为 `suspended`（原因 `blackout_overlap`）；查不到依据的估算同样停用（`unverifiable_basis`）。依据未触及窗口的估算保持 `active`，照常入账。已封账期不受影响，分户电量照旧。
2. 停用的估算只能用辐照量单特征 Huber 回归重算（`recompute_solar_gap`，`feature_set='irradiation_only'`），不再读取参照支路。重算失败时估算保持挂起，可重复派发重试，成功后恢复 `active`。
3. 挂起估算或缺可信电量的时段会拒绝封账，直到重算补齐；封账只计入 `active` 估算。
4. 失准前已排队的双特征重建任务在执行时复查失准窗口，触及即失败，绝不把失效结果写回。对未生成估算的缺段，调度接口会自动改派辐照重算任务。


## 开发与结构

| 路径 | 范围 |
|---|---|
| `backend/core/` | JWT、审计、持久任务、Redis 心跳及错误处理 |
| `backend/domain/` | 归集期、表计换装、缺段、同表桥接、参照失准隔离、协议和结算 |
| `backend/migrations/` | 设备、期数、输入证据、模型结果及封存凭单 |
| `gateway/` | Nginx HTTP 反向代理 |

容器使用 Python 3.11、FastAPI、scikit-learn、PostgreSQL 16 和 Redis。Compose 启动 API、Nginx、worker、数据库及 Redis 共五服务。默认 `SEED_DEMO=true`。可以在本机修改 `JWT_SECRET`、`DB_PASSWORD` 和各 `DEMO_*_PASSWORD`。本地开发先用 `pip install -r backend/requirements.txt` 安装依赖，配置 `DATABASE_URL`、`REDIS_URL`、`PROJECT_ID` 和 `JWT_SECRET`，再于 `backend/` 启动 `uvicorn main:app` 与 `python -m core.queue_worker`。

光照分层在 `interval_metering.py` 和 `020_meter_evidence.sql`。观测类型为 `normal`、`swap`、`missing`，同样在这两个文件定义。归集状态在 `010_branches_and_periods.sql`、`accounting_period.py`、`period_settlement.py`。参照失准窗口、估算挂起状态（`active`/`suspended`）与依据留存在 `050_reference_blackouts.sql`、`reference_trust.py`、`blackout_routes.py`。角色见各路由依赖、`001_core.sql` 和 `scripts/seed_demo.py`。

许可证参见 [LICENSE](LICENSE)。
