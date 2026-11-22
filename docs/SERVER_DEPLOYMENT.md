# Linux CPU 公网部署验证

目标为 5～20 个管理员分配的账号、各自独立工作区、一个 CPU worker。Linux CPU 镜像已在 WSL2 Docker 引擎构建成功；22 项 API、真实 PostgreSQL/Redis/RQ 与备份恢复测试通过，禁网 CPU OCR 合成验证通过。公网 HTTPS、实际用户和生产负载仍待验收，尚未达到公网发布条件。

## 初始化

1. 使用受信任的 Linux Docker 主机，配置域名 DNS 和 HTTPS 所需入口。不要关闭 TLS 校验以绕过镜像下载证书错误。
2. 从 `deploy/.env.example` 创建仅本地的 `deploy/.env`。生成足够长、URL 安全的随机数据库口令，填写实际域名，不使用示例值。
3. 执行：

```sh
docker compose --env-file deploy/.env -f deploy/compose.yml config --quiet
docker compose --env-file deploy/.env -f deploy/compose.yml build
docker compose --env-file deploy/.env -f deploy/compose.yml up -d
docker compose --env-file deploy/.env -f deploy/compose.yml exec api python -m platform_app.cli account admin --admin
```

账号命令交互输入密码，不把密码放进命令行。普通账号去掉 `--admin`。重置使用 `reset-password 用户名`，并撤销该账号全部会话。首版没有邮件找回或开放注册。

只有反向代理发布 80/443；数据库、Redis、API、worker 保留在内部网络。Caddy 提供 TLS。迁移完成后才启动 API/worker，业务数据和模型保存在独立卷中。

上传支持图片、PDF、CSV；默认单文件 100MB、单批 1GB、PDF 200 页、图片 2500 万像素。JSON 请求默认 1MB。读取/上传/任务/下载均验证当前账号身份；JSON 修改及上传需要 CSRF。未认证上传在解析文件前拒绝。用户只能修改自己的工作区。

模型通过管理员任务安装，或将哈希校验通过的模型放入 `/data/models`。使用明确的模型目录，不依赖自动下载任意版本。Linux GPU 不属于本次已验证范围。

## 任务及容量

只运行一个 API 调度器和一个 RQ worker。每用户最多两个未完成任务；同一工作区任务与修改互斥。任务元数据在 PostgreSQL；Redis 中的排队状态可从数据库恢复。执行中进程异常退出时标记中断，不自动重跑导出。不要直接扩容多个 API/worker，先完成容量、调度与模型内存验证。

首版须在目标 CPU 上测量文件处理时间、峰值内存、队列等待、上传磁盘和备份时间，再确定服务器配置。现有 Windows CPU/GPU 数据不能作为 Linux 容量保证。

## 备份恢复

维护前停止入口接收新任务，等待队列清空，然后停止 API 和 worker，保持数据库运行。备份目录应属于受控运维目录，单独限制访问权限；不要提交或上传业务备份到代码仓库。

```sh
docker compose --env-file deploy/.env -f deploy/compose.yml stop proxy api worker
docker compose --env-file deploy/.env -f deploy/compose.yml run --rm -v /secure/backups:/backup api python -m platform_app.backup backup /backup/invoice-backup.tar.gz --offline-confirm
```

脚本使用 `pg_dump` 与停写后的运行数据归档。归档路径必须是不存在的新路径，且位于运行数据目录之外。

恢复必须使用**新数据卷和空数据库**，将相同配置指向恢复目标后执行 `python -m platform_app.backup restore 归档路径 --offline-confirm`，再启动 API/worker。脚本拒绝覆盖非空目录/数据库、拒绝危险归档路径，并按哈希重新定位原件。SQLite 自动测试和 PostgreSQL 17 隔离容器合成备份恢复通过；实际生产数据恢复仍须演练。镜像使用 PostgreSQL 17 客户端，避免旧 pg_dump 与服务器不兼容。

工作区删除要求所有者权限和当前 revision，并禁止删除有任务的工作区；同时删除其独立原件、缓存与下载结果。运维备份有独立保留周期，删除在线工作区不会自动删除历史备份，正式上线前需明确备份保留和销毁规则。

## 上线验收门槛

- 真实 Linux 镜像成功构建；模型初始化与合成推理成功。
- PostgreSQL/Alembic、Redis/RQ、排队及 worker 中断恢复集成测试通过。
- HTTPS 浏览器登录、注销、重置密码、CSRF、账号隔离、上传/下载、配额验证通过。
- 停写备份后向全新环境恢复，字段、人工值、关联和原件哈希一致。
- 完成依赖审计、CPU/磁盘容量和真实业务验收。

任一项未完成，都不能声明公网版本已验收或迁入生产票据。
