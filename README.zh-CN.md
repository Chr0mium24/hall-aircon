# hall-aircon

**NTU Hall Aircon** App（`sg.daikin.ntu.ntu_mobile`，新加坡南洋理工宿舍使用的大金 Flutter 空调 App）的纯 HTTP 命令行客户端。支持一次性开关/控温/风速/摆风控制、每日定时任务，以及温度实验小工具。

> ⚠️ 本工具调用的是 App 自身的官方接口，**不绕过任何计费/额度系统**——开空调是否扣费、余额是否足够，全部由服务端决定，与 App 行为完全一致。

English docs: [README.md](./README.md)（英文主文档）

## 功能

- 登录（学生 SSO 或普通邮箱密码通道），token 持久化到本地
- 一次性控制：开关机、温度、风速、摆风
- 每日定时（如 07:30 自动开机、23:00 自动关机）
- 状态 / 余额 / 用量历史 / 绑定与默认空调管理
- 附加工具：温度实验、滞回恒温控制器

## 安装

需要 Python ≥ 3.12 和 [uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/Chr0mium24/hall-aircon.git
cd hall-aircon/client
uv sync
```

CLI 入口是 `hall-aircon`，通过 `uv run hall-aircon ...` 运行（或先激活虚拟环境）。

## 登录

除 `login` 外所有命令都需要 token。token 保存在 `~/.hall_aircon_token`（可用 `--token-file PATH` 或环境变量 `HALL_AIRCON_TOKEN_FILE` 覆盖）。

### 方式一：NTU 学生 SSO（默认）

NTU 学生走 NTU ADFS / SAML 流程，与 App 内 WebView 登录一致：

```bash
uv run hall-aircon login YOUR_EMAIL@e.ntu.edu.sg
# Password: ********   （交互式输入）
```

非交互方式：

```bash
uv run hall-aircon login YOUR_EMAIL@e.ntu.edu.sg --password '你的密码'
```

密码也可以通过环境变量 `HALL_AIRCON_PASSWORD` 传入。

### 方式二：普通邮箱 + 密码

如果账号走普通密码通道（非学生 SSO）：

```bash
uv run hall-aircon login your@email.com --password '你的密码' --password-channel
```

### token 过期

如果 API 开始返回鉴权错误，重新执行 `hall-aircon login` 即可（新 token 覆盖旧文件）。

## 用法

```bash
# 查看用户与空调列表（拿到空调 code、确认默认/在线状态）
uv run hall-aircon me

# 简洁状态一览
uv run hall-aircon status
uv run hall-aircon balance
uv run hall-aircon history --limit 10

# 一次性控制（作用于默认空调，见下）
uv run hall-aircon power on
uv run hall-aircon power off
uv run hall-aircon temp 24
uv run hall-aircon fan 3
uv run hall-aircon flap 1

# 绑定 / 切换默认空调（code 见 me 输出）
uv run hall-aircon pair <空调代码>
uv run hall-aircon default <空调代码>

# 每日定时（前台运行，Ctrl+C 停止）
uv run hall-aircon schedule --at "07:30 on" --at "23:00 off" --at "12:00 temp:26"

# 登出（服务端 token 失效并删除本地文件）
uv run hall-aircon logout
```

定时动作支持：`on`、`off`、`temp:26`、`fan:3`、`flap:1`。长期运行建议配合 `nohup` / launchd / systemd。

### 局域网 Web 面板

启动局域网控制面板、温度曲线和滞回控温：

```bash
uv run hall-aircon web --host 0.0.0.0 --port 8080
```

然后访问 `http://树莓派地址:8080`。面板默认每 30 秒刷新状态，后台按配置间隔（默认 60 秒）采集温度。智能控温的规则：

- **生效时段**：只配置的每天时间窗口内（支持跨天，如 22:00–07:00；两个时刻相同 = 全天）才执行；时段结束时，若空调是控温开的会自动关闭，手动开的则不碰
- **滞回开关**：室温 ≥ 目标 + 回差 自动开机（按设定温度制冷），室温 ≤ 目标 − 回差 自动关机
- **双向防抖**：`最短开机`/`最短关机` 分钟内的相反操作会被跳过，避免快速循环

所有配置项在面板表单修改，服务端做范围与格式校验；控温状态（上次操作时间等）持久化到 `web-config.json`，重启后防抖计时不丢失。该面板没有额外登录层，只适合放在可信局域网内。

### 实验工具

```bash
# 温度实验：设定温度开机，采样室温，自动关机并画图
uv run hall-aircon experiment --minutes 10 --setpoint 22

# 滞回恒温控制器：通过开关空调把房间维持在目标温度
uv run hall-aircon thermostat --target 28 --setpoint 22

# 画恒温器 CSV 日志曲线
uv run hall-aircon plot data/thermostat.csv
```

## API

所有命令均请求 `https://apintu-prod.daikinpayu.com`。完整接口说明见 [docs/api.md](docs/api.md)。

## 常见问题

- **登录报 "Invalid value"**：服务端会校验 email 是否为系统内有效账号；`fcm_token` 实测可选。
- **控制命令报错**：先 `hall-aircon me` 确认空调已绑定、是默认空调（`default_account`）、状态在线（`status`）。
- **token 过期**：重新 `hall-aircon login`（token 存于 `~/.hall_aircon_token`）。

## 免责声明

独立逆向工程项目，仅供个人使用与学习。与南洋理工大学及大金公司无任何关联，亦未获其授权。使用风险自负。

## 许可证

[MIT](LICENSE)
