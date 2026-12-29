# 共享账本接口

所有接口使用原有 Bearer JWT 和响应包。旧 V1 的账单、分类、标签、日历和统计路由继续指向个人账本。显式账本路由同时适用于个人账本和共享账本。

## 账本与邀请

| 操作 | 方法与路径 | 说明 |
| --- | --- | --- |
| 账本列表 | `GET /api/v1/ledgers` | 返回 `{ items }`，个人账本优先 |
| 创建账本 | `POST /api/v1/ledgers` | 传 `name`，`timezone` 默认 `Asia/Shanghai`。创建者为管理员 |
| 账本详情 | `GET /api/v1/ledgers/{ledger_id}` | 返回 `{ ledger, members }`，成员含 `role` 和 `is_self` |
| 修改账本 | `PATCH /api/v1/ledgers/{ledger_id}` | 管理员可更新共享账本的名称或时区。历史账单保留已存储的归属日期 |
| 创建邀请 | `POST /api/v1/ledgers/{ledger_id}/invites` | 管理员可设置 `expires_in_hours`（默认 72）和 `max_uses`（默认 `null`）；返回邀请码和有效期 |
| 预览与加入 | `GET /api/v1/ledger-invites/{code}`、`POST /api/v1/ledger-invites/{code}/join` | 预览不消耗次数。有效成员重复加入不消耗次数，退组后可持有效邀请重入并恢复为普通成员 |
| 改角色与移除成员 | `PATCH`、`DELETE /api/v1/ledgers/{ledger_id}/members/{user_id}` | 管理员改角色时传 `{ role }`。管理员本人使用退出接口 |
| 退出 | `POST /api/v1/ledgers/{ledger_id}/leave` | 传承管理员后可退出。最后一位成员可直接退出，同时撤销该账本的所有邀请 |

邀请签发者退出、被移除或降为普通成员时，其已签发的邀请会被撤销。共享账本创建后即可使用 9 个全局系统分类，包括兜底「其他」。有效成员可读取账单、分类、标签、日历和统计，也可新增账单和标签。管理员管理分类与标签。账单删除和恢复限创建者或管理员。

## 显式账本记账与统计

在原业务路径前加上 `/api/v1/ledgers/{ledger_id}`。例如 `GET /api/v1/ledgers/{ledger_id}/expenses` 接受 `created_by_user_id`。账单响应新增 `version` 和 `created_by: { user_id, nickname }`。共享编辑传入读取时的 `expected_version`，个人显式编辑可省略。编辑重放先验证当前成员资格，再按请求键去重。

显式统计概览的 `member_breakdown` 按创建者聚合排除之后的消费，按消费金额降序。成员退出后，历史支出继续计入。显式个人概览返回空数组。

| HTTP 与业务码 | 客户端处理 |
| --- | --- |
| `403 / 40301` | 当前角色权限不足 |
| `403 / 40302` | 非有效成员。离线同步停止自动重试，保留草稿 |
| `409 / 40901` | 版本冲突或幂等键冲突。保留编辑内容并刷新 |
| `409 / 40902` | 最后一位管理员需先转让管理权限 |
| `400 / 40002` | 邀请过期、撤销或次数耗尽 |
| `404 / 40401` | 目标资源或邀请码不存在 |

导出由客户端根据统计和明细生成。部署前确认数据库已初始化为 MySQL 8.0 基线 `1000_mysql_baseline`（执行 `backend/alembic/versions/1000_mysql_baseline.sql` 或运行 `alembic upgrade head`）。详见 [部署与迁移指南](backend-deployment.md)。
