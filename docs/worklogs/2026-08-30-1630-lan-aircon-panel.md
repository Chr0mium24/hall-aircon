# 局域网空调面板

## 任务目标

把现有空调 CLI 扩展成可在局域网访问的 Web 面板，并支持温度曲线和自定义滞回控温，后续部署到 Raspberry Pi 常驻运行。

## 实施计划

1. 复用现有 API 客户端，增加 HTTP JSON API。
2. 增加遥控器界面、状态刷新和温度曲线。
3. 增加可持久化的控温配置与后台采样线程。
4. 本地验证后部署到树莓派并配置 systemd。

## 实际改动

- 新增 `client/hall_aircon/web_app.py`：局域网 HTTP 服务、控制接口、状态采样、JSONL 温度记录和滞回控温。
- 新增 `client/hall_aircon/web.html`：空调控制、状态、温度曲线和控温设置界面。
- 新增 CLI 子命令 `hall-aircon web`。
- 更新中文 README 和文档索引。

## 验证过程与结果

- 使用 `uv sync` 安装依赖成功。
- `uv run python -m compileall -q hall_aircon` 通过。
- CLI 能解析 `web --port 18080` 子命令。
- 本地验证通过后已部署到树莓派；token 以 600 权限复制到 `/home/rsbp/.hall_aircon_token`。
- 树莓派使用 Python 3.13 和 uv 重建 ARM64 虚拟环境，systemd 服务已启用并运行。
- 从局域网访问 `http://192.168.50.1:8080/api/status` 成功，返回真实空调状态和温度。

## 遗留问题或后续事项

- 需要在可信局域网内访问面板；当前没有应用层登录。
- 如需远程访问，应通过 Tailscale ACL/分享机制保护 8080 端口。
- 面板当前没有应用层登录，仅适合可信局域网。
