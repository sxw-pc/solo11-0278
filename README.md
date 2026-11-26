# 跨集群卷复制切换与写入主权庭

离线模拟已供给卷的跨集群复制和事故切主。卷主权、连续复制水位和接管计划是三个独立状态机：旧主必须有围栏回执，新副本必须拥有满足恢复点的连续确认日志及目标挂载回执，才会生成新写入任期。项目不连接真实存储设备，也不执行常规卷供给或快照恢复。

Python 3.11+ 标准库与 SQLite 即可运行。在仓库根目录执行：

```bash
python -m cloudcourt demo --db demo.sqlite
python -m cloudcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

三个入口为 `authority`、`replica`、`failover`，各有 normal/failure JSON fixture。`python -m cloudcourt authority --db state.sqlite --fixture fixtures/authority-normal.json` 可单独运行主权子系统。`report` 展示所有输入及裁决。事件 ID 幂等，异内容拒绝；SQLite IMMEDIATE 事务保护跨表状态。真实业务测试必须同时核对写任期、日志缺口与围栏回执，不能只看最大复制序号。
