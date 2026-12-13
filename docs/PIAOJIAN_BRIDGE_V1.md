# 票笺内部业务协议 v1（设计稿）

适用未来的 WebView2 → C# → InvoiceEngine 标准输入输出桥。当前 0.4.0 不支持这些新方法。C# 保留本地文件选择、权限校验和路径解析，页面只传记录 ID 和主机发放的目标目录句柄。Python 独占写票夹，禁止两个程序同时写一个数据库。

## 消息和生命周期

沿用 UTF-8 单行 JSON。启动握手扩展为 `{"ready":true,"versions":[1]}`，缺少 versions 时只发送旧方法。每个进程内 seq 递增，task_id 为客户端生成的唯一字符串，所有响应回显 v、seq 和 task_id。以下为合成示例。

```json
{"v":1,"seq":7,"task_id":"demo-7","method":"recognition.run","payload":{"ids":[17],"engine":"rapid","force":true}}
{"v":1,"seq":7,"task_id":"demo-7","progress":{"stage":"read","page":1,"pages":1}}
{"v":1,"seq":7,"task_id":"demo-7","result":{"items":[{"id":17,"revision":4,"state":"review"}]}}
```

每个请求只返回一次 result 或 error 终态。错误保留原有字符串并增加 code 和 retryable，例如
```json
{"v":1,"seq":8,"task_id":"demo-8","error":"记录已更新，请重新加载","code":"CONFLICT","retryable":false}
```
版本、参数、文件摘要、引擎不可用、导出目录不可写分别返回 VERSION、INVALID、SOURCE_CHANGED、ENGINE_UNAVAILABLE、DESTINATION。不可静默改用其他引擎。用户可改用 rapid 或更换导出目录后新建任务。相同 task_id 和相同载荷重放已有结果，不重复写库或生成副本，载荷不同返回 CONFLICT。

现有同步读取循环需改成接收线程与单写入执行队列。控制消息 `{"v":1,"seq":9,"task_id":"demo-9","method":"cancel","payload":{"target":"demo-7"}}` 立即答复 accepted 布尔值。排队任务移除，运行任务在页、文件或提交前检查取消，清理未提交的临时输出并返回 CANCELLED 和已完成记录 ID。原生推理等待本页结束。提交已开始则拒绝取消，原任务仍返回真实结果。重启后未终结任务标记 INTERRUPTED，核对摘要与修订后才允许续跑。

## 方法

所有 ID 为票夹内正整数，revision 为非负整数。批量写入以记录为单位，组调整使用单事务。金额为十进制字符串，日期为 YYYY-MM-DD，有时间信息时另存原始精度。下表列出 payload 和 result 成员。

|方法|请求|结果和持久化|
|---|---|---|
|recognition.capabilities|空对象|engines 数组，每项含 id、available、reason、devices。rapid 默认，paddle-cpu、paddle-gpu 可选|
|recognition.run|ids、engine、force，可选 device|items 含 id、revision、state。读前校验摘要，写前校验版本，只更新识别层|
|review.detail|id|id、revision、digest、fields、candidates、issues、reviewed、group_ids。候选包含来源文件 ID、页、坐标和置信度，可缺坐标|
|review.save|id、revision、patch、confirm|返回新 revision、reviewed、issues。patch 仅传改动，逐字段操作 set、clear 或 reset。冲突不写入，确认时重验必填项|
|attachments.match|ids、strategy（strict 或 assisted）|candidates 含 invoice_id、attachment_id、score、reasons、conflicts，仅建议，不落组|
|groups.update|revision（组集合版本）、groups（组 ID、发票 ID、附件 ID、来源选择）|新 revision、groups。检查归档、重复归属及空组，人工关系优先|
|export.preview|ids、copies、extended、uploader、destination_id|plan_id、rows、conflicts、total。固定顺序、版本、摘要及目标，不生成文件|
|export.execute|plan_id|batch_id、count、total、artifacts。复检快照、重复票号和可写性，在目标目录暂存后整体提交，按批次记录历史。过期返回 CONFLICT|

## 字段对应与保真规则

按原件字节 SHA-256 匹配，保留票夹整数 ID、工作区 ID 和文档 ID。相同摘要只复用原件，不自动合并业务组或覆盖人工值。候选来源单独保存，字段有效状态为 auto、manual、cleared、unset 或 failed。未出现的 patch 保持原值，set 写人工值，clear 显式清空并阻止重扫回填，reset 解除人工覆盖后重新取识别层。缺失与失败都可显示为空，失败必须携带原因。

|票笺|工作台或统一字段|语义|
|---|---|---|
|number、date、amount、type|invoice_number、invoice_date、invoice_amount、invoice_type|票号保留前导零，金额保留两位小数|
|paid_date、paid|payment_time、paid_amount|日期精度为日，实付缺失留空。paid_amount 是协议字段，适配器只从明确的实付候选取值|
|uploader、purpose|business_metadata 中的 uploader、purpose|用途和商品明细 items 分开保存|
|seller、buyer、tax、net、remarks|同名票夹扩展字段|无法对应的值保留于扩展字段，禁止丢弃|
|edits、fields|overrides、detected|edits 的字段存在性优先。旧 fields 已合并人工值，不能反推原识别结果，缺失候选记为未知|
|新增订单日期、最终选用日期|order_time、transaction_reference_time|保存来源、精度、选择原因和手动锁定状态，切换来源不得改写原始三个日期|
|state、issues、exported、batches|reviewed、问题集合、批次快照|可导出与人工确认分开。未证明人工确认的旧记录不自动设为已确认|

### 合成字段样例

```json
{"id":17,"workspace_id":"synthetic","document_id":"BX0017","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","fields":{"number":"000017","date":"2026-01-03","amount":"113.00","paid":"","paid_date":"2026-01-05","purpose":"文具"},"edits":{"paid":"","purpose":"文具"},"rescan":{"purpose":"纸张","paid":"99.00"},"expected":{"invoice_number":"000017","invoice_date":"2026-01-03","invoice_amount":"113.00","payment_time":"2026-01-05","paid_amount":null,"purpose":"文具"}}
```

样例摘要仅作占位。通过 `python -m pytest tests/test_studio_contract.py` 验证文档的字段语义和重扫示例。该测试不连接真实票夹，也不表示未来接口已经实现。
