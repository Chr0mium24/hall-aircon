# 空调面板 UI 重设计

## 任务目标

通过 SSH 检查树莓派上的实际运行版本，重做空调 Web 面板 UI，并将温度曲线替换为 ECharts。

## 实施计划

1. 对比电脑仓库与树莓派部署目录，确认实际服务入口和数据接口。
2. 重做面板布局、状态信息、快捷控制和智能控温区域。
3. 使用 ECharts 绘制室温与设定温度曲线，并支持时间范围切换。
4. 在本地验证后同步到树莓派，用实际服务地址检查页面。

## 实际改动

- 重写 `client/hall_aircon/web.html`：新增深色响应式仪表盘、空调状态总览、快捷控制、智能控温状态和移动端布局。
- 使用 ECharts 5.5.1 绘制平滑室温曲线和虚线设定温度曲线，增加 2 小时 / 12 小时切换。
- 更新 `client/hall_aircon/web_app.py`，让 `/api/readings?limit=N` 读取指定数量的历史记录。
- 通过 SSH 确认树莓派服务为 `hall-aircon-web.service`，部署路径为 `/home/rsbp/hall-aircon-client`。

## 验证过程与结果

- `uv run python -m compileall -q hall_aircon` 通过。
- 通过 SSH 将页面同步至树莓派，实际地址 `http://192.168.50.1:8080` 已显示新版白底页面、真实房间号和 `27°C` 实时温度。
- 通过浏览器自动化检查页面标题、状态卡片、控制按钮和智能控温表单均正常渲染；页面加载 ECharts 5.5.1。
- `/api/readings?limit=2` 返回 2 条记录，时间范围参数已生效。
- 因 systemd unit 的重启操作需要 sudo 密码，无法直接用 SSH 非交互会话重启；已先用 `rsbp` 用户后台启动同一服务恢复 8080。建议后续执行 `sudo systemctl restart hall-aircon-web.service`，让 systemd 重新接管进程。

## 遗留问题或后续事项

- ECharts 当前通过 jsDelivr CDN 加载；若树莓派所在网络无法访问 CDN，需要改为随项目部署本地静态文件。
