# mimotion-web

[![docker](https://github.com/DTQEight/mimotion-web/actions/workflows/docker.yml/badge.svg)](https://github.com/DTQEight/mimotion-web/actions/workflows/docker.yml)

自托管的 Zepp Life（小米运动）刷步服务，Web 管理端 + Docker 部署。功能对齐 [mimotion](https://github.com/TonyJiangWJ/mimotion)，但不再依赖 GitHub Actions，可部署在自己的 NAS / 服务器上，账号、定时、推送、步数全部在页面里管理。

## 功能

- **多账号**：增删改、启用/停用、单独测试登录、清除登录缓存
- **定时执行**：每天任选多个整点，分钟可随机；每个小时只执行一次，不会重复跑
- **步数控制**：最小/最大步数，按时间线性缩放（22:00 达到最大值）
- **同日只增不减**：同一天多次执行，后一次一定高于前一次，不会回退
- **账号独立配置**：每个账号可单独设置执行小时和步数范围，留空则用全局
- **推送**：PushPlus、企业微信机器人、Telegram，支持「每次都推 / 仅失败推送 / 关闭」和推送整点限制
- **步数趋势**：近 7 / 14 / 30 天折线图，按账号查看每天最终步数
- **运行记录**：实时日志、历史记录、失败原因
- **稳定性**：所有接口 15 秒超时、失败自动重试（5/15/30 秒）、推送内容按长度截断
- **安全**：页面访问密码、账号密码与 token 使用 AES 加密存储、跨站请求校验

## 快速开始（Docker Compose）

新建目录并写入 `docker-compose.yml`：

```yaml
services:
  mimotion-web:
    image: ghcr.io/dtqeight/mimotion-web:latest
    container_name: mimotion-web
    restart: unless-stopped
    ports:
      - "18090:8080"
    environment:
      TZ: Asia/Shanghai
      DATA_DIR: /data
      # 首次启动的访问密码，登录后可在页面修改
      APP_PASSWORD: "mimotion"
    volumes:
      - ./data:/data
```

启动：

```bash
docker compose pull
docker compose up -d
```

访问 `http://NAS_IP:18090`，默认密码 `mimotion`，登录后到「设置 → 访问密码」修改。

也可以本地构建：

```bash
docker compose up -d --build
```

### 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `TZ` | `Asia/Shanghai` | 时区，影响定时与日期 |
| `DATA_DIR` | `/data` | 数据目录（SQLite、密钥） |
| `APP_PASSWORD` | `mimotion` | 首次启动的访问密码，已初始化后以数据库为准 |
| `PORT` | `8080` | 容器内监听端口 |

## 使用步骤

1. 登录后进入「账号」，添加 Zepp Life 账号（邮箱或手机号）和密码，可点「测试」验证
2. 到「定时」勾选每天执行的整点，开启「随机分钟」更自然
3. 到「设置」调整步数范围、重试次数、账号间隔，按需开启并发
4. 到「推送」填写企业微信机器人 Key 或 PushPlus Token，可先发测试消息
5. 回到「总览」点「立即执行」验证一次，之后交给定时任务

### 账号独立配置

在「账号 → 编辑」里可以给单个账号设置：

- **自定义执行小时**：如 `8,12,20`，留空使用全局小时
- **自定义最小/最大步数**：留空（0）使用全局

定时任务的执行小时是所有全局小时与账号自定义小时的并集，每个小时只执行“该小时在生效列表里”的账号。「立即执行」不受小时限制，会跑全部启用账号。

## 数据与备份

所有数据在 `./data` 目录：

- `mimotion.db`：账号、配置、token、运行记录、步数历史
- `secret.key`：加密密钥

账号密码和 token 使用 `secret.key` 加密存储，**备份时两个文件要一起备份**，单独拿走数据库无法解密；也不要将 `data` 目录上传到公开位置。

## 更新

```bash
cd /path/to/mimotion-web
docker compose pull
docker compose up -d
```

数据卷不受影响，容器重建后配置自动迁移。

## 本地开发

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt

APP_PASSWORD=mimotion DATA_DIR=./data uvicorn app.main:app --host 0.0.0.0 --port 8080
```

## 项目结构

```
app/
  main.py        FastAPI 入口、登录鉴权、REST 接口
  runner.py      执行引擎（登录态复用、刷步、重试、步数策略）
  schedule.py    定时调度（小时去重、下次执行计算）
  store.py       SQLite 存储（配置、账号、token、历史）
  zepp.py        Zepp / 华米接口封装
  crypto.py      AES 加密工具
  push.py        推送渠道
  static/        前端页面（原生 HTML/CSS/JS + SVG 图表）
Dockerfile
docker-compose.yml
```

## 常见问题

**为什么跨天后步数“变少”了？**
Zepp 的步数按天独立统计，0 点后是新的一天，从 0 开始累计，昨天记录不会被覆盖。同一天内只要「同日步数只增不减」开着就不会回退。

**定时到点没有执行？**
依次检查：定时总开关、选定小时是否包含当前小时、账号是否启用、账号自定义小时是否覆盖当前小时。执行记录里会写明跳过原因。

**推送没收到？**
检查渠道 Key/Token 是否填写、推送模式是否为“关闭”、是否设置了推送整点限制；企业微信消息超过长度会自动分片发送。

**拉取镜像失败？**
`ghcr.io` 在部分网络下不稳定，可在 compose 目录执行 `docker compose up -d --build` 本地构建，或给 Docker 配置代理。

**忘记访问密码？**
用容器内的 Python 重置（会覆盖原密码，不影响账号数据）：

```bash
docker compose run --rm --entrypoint python mimotion-web \
  -c "from app.store import Store; s=Store('/data'); s.set_web_password('新密码'); print('ok')"
```

**账号会被风控吗？**
任何刷步工具都有风险。建议每天 3~4 次、步数范围贴近真实（如 8000~20000），不要多账号在同一网络下高频执行。

## 免责声明

本项目仅供个人学习与技术研究使用，与 Zepp / 小米 / 华米官方无关。使用本工具可能违反平台用户协议，存在账号被限制或数据被清除的风险，请自行评估并承担后果。

## 致谢

接口逻辑参考 [mimotion](https://github.com/TonyJiangWJ/mimotion) 与 [Zepp_API](https://github.com/hanximeng/Zepp_API)。
