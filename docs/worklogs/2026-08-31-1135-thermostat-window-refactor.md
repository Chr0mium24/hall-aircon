# Web 面板智能控温重构：时间窗口 + 双向防抖

## 任务目标

修复面板控温不使用 min_on/min_off 防抖的问题；为智能控温增加每日生效时间窗口（而不是开启后 24h 全天生效）；UI 保持现有风格的前提下重排、业务逻辑整体重构。

## 实施计划

1. 抽出纯决策核心 `thermostat_core.py`（时间窗口 + 滞回 + 防抖，无 I/O，可测试）。
2. 重写 `web_app.py`：配置校验、防抖状态持久化、时段结束自动关闭控温开启的空调、`/api/status` 输出控温实时状态。
3. 重写 `web.html`：样式不变，智能控温卡片重排为 控温目标 / 生效时段 / 防抖 三组，新增时段与分钟输入。
4. 单元测试 + 本地冒烟 + 部署树莓派实测。

## 实际改动

- 新增 `client/hall_aircon/thermostat_core.py`：`parse_hhmm`、`in_active_window`（跨天支持、相等=全天）、`ThermostatState`、`decide()`；边界语义与 CLI 版控制律一致（`>=` 开 / `<=` 关，此前 web 版用严格比较导致整数温度下回差 1.0 永不触发）
- 新增 `client/tests/test_thermostat_core.py`（18 例，unittest 标准库）
- 重写 `client/hall_aircon/web_app.py`：`_coerce` 配置校验（数值钳制、HH:MM 格式、非法 400）；`thermostat_state`（last_action/last_action_at/external_on）持久化进 web-config.json；monitor 循环识别手动 0→1 开机（external_on），时段结束绝不关手动会话；`/api/status` 新增 `thermostat` 块（enabled/in_window/window/last_action）
- 重写 `client/hall_aircon/web.html`：CSS 保留，智能控温卡片拆分为三组表单（含 `<input type="time">`），badge 三态（运行中/时段外/已关闭），新增上次自动操作展示
- README.zh-CN.md / README.md：补充面板控温规则说明

## 验证过程与结果

- `compileall` 通过；`unittest discover` 18/18 通过（窗口、跨天、边界、双向防抖、时段结束关闭、手动会话豁免）
- 本地冒烟（8099）：页面新控件渲染、合法配置写入持久化、非法时间/数字均返回 400
- 部署：rsync 覆盖树莓派 `hall_aircon/`，sudo 不可用改用 kill + `Restart=on-failure` 自愈重启（journalctl 确认 restart counter 1，正常拉起）
- 线上：`/api/status` 返回新字段，`thermostat_enabled` 保持 false（旧配置文件兼容读取），页面新 UI 正常

## 遗留问题或后续事项

- CLI 版 `thermostat.py` 逻辑更全（积分兜底、max_on、CSV）但与 web 版各自实现；后续可让 CLI 复用 `thermostat_core` 统一控制律
- 部署后曾出现：重启走 systemd 自愈（需要 sudo 密码的路径没有打通），可考虑给 rsbp 配一条免密 sudoers 规则

## 追加修订（11:35 用户反馈）

- 状态点恒绿 → 加 `#state-dot`：运行中绿、关闭灰（`.dot.idle`）、异常红，随 refresh 实时切换
- 温度只能按预设档快跳 → 快捷控制加 `−/+` 步进器（±1℃，钳制 16–30，基于当前设定值）

## 追加修订（11:48 整页布局重写）

- 页面结构：状态条（房间、大温度、状态点、参数 chips）+ 电源 icon 单键（当前状态互斥开/关，绿发光/灰）→ 全宽趋势图（工具栏一行）→ 双列（快捷控制 | 智能控温）
- 删除原左右跨行 hero 留白、开机/关机双按钮、三个大 stat 块；背景改淡灰衬托卡片
- JS 逻辑仅增 `curPower`/`togglePower()`，其余（控温/图表/防抖）不变；node --check + bsk 截图验证

## 追加修订（12:10 图表 K 线化）

- 预设档语义改为视窗宽度（K 线式）：预载最近 48h 数据，2h/4h/12h 设定 dataZoom 初始窗口，拖滑块任意回看；日期查询仍为 from/to
- 删除 toolbox 框选工具；保留滚轮/滑块缩放平移，用户手动缩放后 30s 自动刷新不再重置视角
- markArea 叠加空调运行状态带（蓝底 #2880dc17，由 readings 的 power 字段区间生成），图内图例说明
- 修掉自伤的三处：重复方法定义、`LinearGradient` 收尾 `}` 与 `)` 顺序错误、多余 `)`；node --check 通过
- 验证：DOM 确认 12h 激活切换正常；首屏截图确认蓝底带/无工具箱/2h 窗口贴 48h 数据；12h 视窗宽度与用户端效果待用户确认（bsk 对后台 tab 截图冻结在旧帧）

## 追加修订（11:40 图表重写）

- 温度趋势改为时间轴 + ECharts dataZoom（拖选/滚轮/滑块）+ toolbox 框选放大，档位 2h/4h/12h + 日期范围查询
- 室温曲线用自适应滑动平均拟合（窗口随数据量变化，2h≈15min、12h≈37min），消除整数 ℃ 跳变；tooltip 标注“滑动平均”
- 删除底部的“设定温度”虚线参考线系列
- 后端 `/api/readings` 支持 `from`/`to` ISO 过滤（上限 2 万条），旧 limit 模式兼容
- 验证：18 单测 + 本地 smoke + 树莓派实际查询 1127 条；bsk 截图确认平滑曲线/滑块/工具箱，日期防呆提示正常（bsk 对 date input 键盘模拟失真，真人日历控件不受影响）

## 追加修订（11:35 用户反馈验证）

- 已上线验证：bsk 实测 `dotClass="dot idle"`、步进器显示 24°、三组表单正常；截图确认布局