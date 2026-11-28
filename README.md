# 跨集群卷复制切换与写入主权庭

离线模拟已供给卷的跨集群复制和事故切主。卷主权、连续复制水位和接管计划是三个独立状态机：旧主必须有围栏回执，新副本必须拥有满足恢复点的连续确认日志及目标挂载回执，才会生成新写入任期。项目不连接真实存储设备，也不执行常规卷供给或快照恢复。

Python 3.11+ 标准库与 SQLite 即可运行。在仓库根目录执行：

```bash
python -m cloudcourt demo --db demo.sqlite
python -m cloudcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

四个入口为 `authority`、`replica`、`failover`、`recovery`，各有 normal/failure JSON fixture。`python -m cloudcourt authority --db state.sqlite --fixture fixtures/authority-normal.json` 可单独运行主权子系统。`report` 展示所有输入及裁决。事件 ID 幂等，异内容拒绝；SQLite IMMEDIATE 事务保护跨表状态。真实业务测试必须同时核对写任期、日志缺口与围栏回执，不能只看最大复制序号。

`recovery` 子系统把封卷恢复编制为读机可执行的整段读序：`compile` 在事故不可用载体与实读拍限内搜索该任期连续确认的整段，按实际累计拍最短、同拍按段号序列断平，实读核对连续、封签与期限后才事务签发，绑定卷 UID、写入任期、不可用载体与封卷目标；`open` 按库中冻结参数冷开重读。`python -m cloudcourt compile --db unit.sqlite --label fast --limit 3 --unavailable b` 直接签发，`python -m cloudcourt cold --db unit.sqlite` 冷开全部已签发恢复单。`python -B -m tools.recovery_reader` 从空库实跑写任期、复制分段与确认事件，编制三拍跨盘快读单与四拍同盘封闭单，对照常规单盘方案，并在撤确认后验证拒读与禁止签发。
