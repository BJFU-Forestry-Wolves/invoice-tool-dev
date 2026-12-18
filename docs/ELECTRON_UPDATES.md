# Electron 工作台增量更新

适用于 Windows x64 安装版及便携版。旧版本首次接入需安装完整 Setup 或解压完整 ZIP。工作台、票笺和浏览器的更新渠道独立。

## 使用方式

- 首次提示关闭后，本次不检查，下次启动再询问。选择「永不接收更新」需二次确认，可在顶部版本入口重新开启。
- 授权后主窗口及服务就绪再延迟 5 秒，每次进程启动最多自动检查一次，超时 8 秒。只向固定 GitHub 仓库查询公开发行信息，下载会访问 GitHub 发行资源域名。更新模块不上传工作区、票据、密钥或本机识别结果。
- 「稍后提醒」只关闭本次提示。「跳过此版本」持续忽略该版，出现更高版本时恢复。手动检查可以看到已跳过版本，不改变自动检查授权。
- 下载由用户发起，可暂停续传。重启前请保存全部修改、关闭复核和预览窗口，等待任务结束。更新需要在程序目录旁创建完整新副本，确保当前用户有写入权限和足够的磁盘空间。
- 无适用补丁、签名不可信、基线有改动或增量超过完整包 70% 时，从官方发行页获取完整包。便携版请解压到新目录，避免混入旧文件。

## 构建与签名

使用专用 Ed25519 密钥。签名机安全保存私钥，密钥与签名产物分离。不能用测试密钥发布正式版。首次创建示例在 PowerShell 中执行，先将 UPDATE_KEYS 指向仓库外权限受限的密钥目录。

```powershell
node scripts/build_update.mjs keygen --private "$env:UPDATE_KEYS/private.pem" --public "$env:UPDATE_KEYS/public.pem"
$env:INVOICE_UPDATE_PUBLIC_KEY = "$env:UPDATE_KEYS/public.pem"
./build-electron.ps1
```

后续构建复用同一公钥。仅公钥 PEM 可放入 Actions 仓库变量 INVOICE_UPDATE_PUBLIC_PEM。现有统一版工作流只构建应用，独立工作台签名由发行机执行。当前构建环境还需 .NET Framework 的 csc.exe。应用包内含 resources/Updater.exe。

使用已验收的完整应用目录和由它生成的 ZIP，向签名工具传入最近最多三个正式版原始目录。旧版本目录需与用户首次解压的目录一致。首个支持更新的版本省略 --old。

```powershell
node scripts/build_update.mjs build --version 0.2.11 --app-dir "$env:NEW_APP" --full-zip "$env:NEW_ZIP" --private-key "$env:UPDATE_KEYS/private.pem" --out-dir "$env:UPDATE_OUT" --notes-file "$env:NOTES" --old "0.2.10=$env:OLD_APP"
```

使用空输出目录。校验版本及嵌入公钥，签名覆盖清单原始 UTF-8 字节。发布标签为 electron-vX.Y.Z，附件包括完整 ZIP、对应 Setup 和各自 SHA-256、update-manifest.json、update-manifest.sig、全部 delta-来源版本-to-目标版本.bin 和 SHA256SUMS。生成脚本不上传文件。测试和预发布不要标为正式发布。

## 离线验收与恢复

```powershell
node --test validation/update-service-unit.mjs validation/update-delta-unit.mjs
./validation/test-electron-updater.ps1
node validation/update-ui.mjs
node validation/update-packaged.mjs
node validation/update-packaged.mjs --installed
```

UI 验证设置 INVOICE_PACKAGED_EXE，模拟桥需本地 Chromium。端到端测试用 INVOICE_UPDATE_APP_DIR 指向测试版目录，INVOICE_TEST_UPDATE_KEY 指向匹配的独立测试私钥。禁止使用正式私钥生成模拟发行物。

事务目录位于程序目录同级，名为 .invoice-update-加随机标识。助手验证新旧文件、等待退出、切换目录，等待新主窗口和后端就绪。启动失败自动回滚。保留 backup 便于核验，会占用额外磁盘空间。断电后若目录切换中断，先保留事务目录，确认工作台已退出。维护人员应先从可信发行记录核实助手、计划和新旧清单，再使用事务目录中的 Updater.exe --recover 和可信 plan.json SHA-256 参数恢复。无法验证时，使用可信完整包恢复程序，切勿执行来源不明的助手。
