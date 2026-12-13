# 票笺主题开发说明

在「偏好设置 → 外观」即时预览，保存后持久化，取消或关闭恢复上次选择。恢复默认会预览跟随系统，仍需保存。首次安装默认 system，升级旧票夹默认 classic。系统变化只影响跟随系统模式。原件图像保留原色，定位标记覆盖在预览上。

## 配置和注册

- 自定义扩展遵循 [v1 JSON Schema](app/themes/theme.schema.json)，参考[海洋蓝示例](app/themes/example-ocean.json)。使用唯一小写 ID、名称、schemaVersion 1、内置 base 和与其一致的 mode。colors 只接受列出的六位十六进制颜色。未声明的值继承基础主题，保留 system、classic、graphite。
- 在受信任的本地构建代码中把配置作为普通 JSON 对象传给 ThemeManager.register。主题模块在业务脚本前加载。不要加载远程资源、执行配置文本、注入 CSS 或放宽内容安全策略。当前版本不提供文件导入或可视化编辑器。
- stage.ps1 将两个内置 JSON 生成为本地 palettes.js。新增扩展若需要重启后仍可用，应在主题管理器初始化时、首次 apply(saved) 之前注册。运行时注册只对当前页面有效。新增主题不要求修改业务组件。
- 界面使用 --color-加字段名的 CSS 变量，例如 --color-primary、--color-onPrimary、--color-sourceHighlight。标题栏和启动背景使用原生明暗适配。外观选择使用独立的 appearance.v1 存储键，原生启动提示保存在数据目录的 appearance.txt，不写入 SQLite。

## 本地 API

```js
const ocean = {
  schemaVersion: 1, id: 'custom-ocean', name: '海洋蓝',
  base: 'classic', mode: 'light',
  colors: { primary: '#2255BC', hover: '#183F92', selection: '#E8F0FF', sidebar: '#172B4D' }
};
if (ThemeManager.validate(ocean)) ThemeManager.register(ocean);
const unsubscribe = ThemeManager.subscribe(({choice, effective, mode}) => console.log(effective));
ThemeManager.preview(ocean.id);
ThemeManager.rollback();
unsubscribe();
```

list 返回可选项，getCurrent 返回用户选择、实际主题和明暗模式。apply 与 preview 均即时应用，commit 持久化当前选择，rollback 恢复已保存值，reset 预览系统模式。非法扩展注册抛出错误，未知选择回退为经典青绿。运行 node studio/tests/theme.cjs 验证示例、非法输入、对比度和系统变化。
