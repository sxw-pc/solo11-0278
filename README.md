# 跨集群卷复制切换与写入主权庭

离线模拟已供给卷的跨集群复制和事故切主。卷主权、连续复制水位和接管计划是三个独立状态机：旧主必须有围栏回执，新副本必须拥有满足恢复点的连续确认日志及目标挂载回执，才会生成新写入任期。项目不连接真实存储设备，也不执行常规卷供给或快照恢复。

Python 3.11+ 标准库与 SQLite 即可运行。在仓库根目录执行：

```bash
python -m cloudcourt demo --db demo.sqlite
python -m cloudcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

三个入口为 `authority`、`replica`、`failover`，各有 normal/failure JSON fixture。`python -m cloudcourt authority --db state.sqlite --fixture fixtures/authority-normal.json` 可单独运行主权子系统。`report` 展示所有输入及裁决。事件 ID 幂等，异内容拒绝；SQLite IMMEDIATE 事务保护跨表状态。真实业务测试必须同时核对写任期、日志缺口与围栏回执，不能只看最大复制序号。

## 目标端挂载窗

`cloudcourt/mount_planes.py` 从签好的硬件窗表和客户合同自动编挂载计划。硬件只准许整窗挂载，不能拆分两个窗的地址拼成新窗；源段未取得原生 ACK 时不挂载任何窗。编译器按客户顺序、每客户候选窗原序做完整组合搜索，只接受首个全体相容的完整计划。写合同还会在保存点内按正序和反序真实调用 `write_view` 落两笔客户试写并逐客户读回，失败即回滚为零挂载和原物理盘，冷开不会看到临时试写。

```bash
python -B -m tools.mount_planes
```

`tools/mount_planes.py` 在真实 SQLite 盘上给出归档只读合同（A=0/1、B=0/4）、独立写合同（A=2/3、B=0/4，冷开六格为 41/9/31/32/42/11）、首个普通安排失败、不可解合同零改零挂载、未确认源不挂载、反序写测与同一请求重开保持身份。合同可用 `{client: {'windows': [...], 'read': [...], 'write': [...]}}`、带 `mode`/`clients`/`order` 的信封、客户记录列表，或另附命名窗表并引用窗名；界面上限为六个客户、每客户六个候选、每窗四格。
