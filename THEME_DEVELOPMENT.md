# Electron Theme API v2

Electron 0.2.6 可使用内置主题和本地主题库。主题文件描述外观，应用单独记录选中的主题和显示模式。安装目录中的两个内置示例也可单独分发。

- [JSON Schema](desktop/theme.schema.json)
- [Endfield Standard](desktop/Endfield-Standard-v2.json)
- [Endfield Nightshift](desktop/Endfield-Nightshift-v2.json)

## 通过工作台制作主题

1. 打开「外观与主题」，选择一个接近目标的内置主题或导入主题文件。内置主题编辑后可另存为用户主题。
2. 编辑「基础配色」「控件配色」和「状态颜色」中的日间、夜间色板。HEX 可直接输入，也可使用取色器。
3. 编辑共享的字体、几何、背景、密度、动画和装饰。右侧样例随有效参数变化。打开「全窗口预览」即可在工作台及已打开的核验、预览窗口查看实际效果。
4. 用「撤销」「重做」调整修改，或用字段旁的「重置」恢复该项。「重置所有修改」会回到本次选中主题时的状态，「恢复默认」会选中 Classic。取消会退出全窗口预览。应用会保存当前选择。
5. 在主题库重命名用户主题后选择「保存更改」。复制和另存为都会创建独立主题。删除正在使用的用户主题会切回 Classic。
6. 选择「导出主题」生成 JSON。主题可通过「导入主题」交换。可直接导入原有五色 v1 JSON，旧版 Electron 配置会在启动时迁移。

## 编写 JSON

填写 `version: 2`、`meta.name` 和日夜两套基础五色。其余参数可以省略。主题文件最大 64 KiB，编码使用 UTF-8。编辑器支持按路径关联 JSON Schema。省略的控件、选中、焦点等颜色由基础色推导，省略的共享参数使用 Schema 中的默认值。

```json
{
  "version": 2,
  "meta": {"name": "Paper Console", "author": "Theme author", "themeVersion": "1.0.0"},
  "palettes": {
    "light": {"background": "#F4F4F2", "panel": "#FFFFFF", "text": "#161616", "accent": "#FFFA00", "border": "#D9D9D6"},
    "dark": {"background": "#191919", "panel": "#222222", "text": "#EDEDED", "accent": "#FFFA00", "border": "#353535"}
  }
}
```

| 路径 | 参数与作用 |
| --- | --- |
| `meta` | `name`、`author`、`description`、`themeVersion` 为纯文本 |
| `palettes.light` / `palettes.dark` | `background`、`panel`、`text`、`accent`、`border` 为必填的 `#RRGGBB`。`border` 是通用分割线 |
| 同上 | `secondary`、`command`、`commandText`、`commandBorder`、`commandHover`、`controlBorder`、`hover`、`quiet`、`selected`、`selectedText`、`focus` 为界面色 |
| 同上 | `success`、`warning`、`error` 与相应的 `*Background` 为状态色 |
| `typography` | `latin` / `numeric` 选 `system`、`saira`、`mono`。 `cjk` 选 `system`、`yahei`、`pingfang`、`noto`。基础字号以 px 计，字间距以 em 计，字宽以百分比计 |
| `geometry` | `radius` 0–16px、`cut` 0–20px、`borderWidth` 1–3px。 `cutPosition` 使用 `bottom-right`、`bottom-left`、`top-right`、`top-left` 或 `none` |
| `texture` | `pattern` 选 `solid`、`hatch`、`grid`、`dots`。角度 0–180 度，间距 4–48px，透明度 0–0.16 |
| `density` | `compact`、`standard`、`comfortable` 控制控件高度、清单行高与间距 |
| `motion` | `duration` 0–400ms，`easing` 选 `standard`、`mechanical`、`snap`、`linear`，`hover` 选 `tint`、`wipe`、`none` |
| `decoration` | `headingPrefix` 选 `none` 或 `slashes`，`numberStyle` 选 `plain` 或 `record`，`sectionMarker` 选 `none`、`bar` 或 `dash` |

运行时另外检查正文、标题栏、选中和状态文字的 4.5:1 对比度，以及控件边界和焦点的 3:1 对比度。编辑器会列出色板、字段和相邻颜色。JSON 接受预设、数值和纯文本。CSS、脚本、外部资源和本地文件引用不可作为主题参数。Windows 强制颜色与减少动效由系统设置优先处理。

## 从 Electron 渲染器使用

工作台通过 preload 提供 `listThemes`、`getTheme`、`validateTheme`、`previewTheme`、`cancelThemePreview`、`saveTheme`、`applyTheme`、`deleteTheme`、`importTheme`、`exportTheme`、`onThemeChange`。主题编辑器的临时预览在取消、关闭、主框架离开或渲染进程结束时释放。主进程从同一个主题生成网页颜色令牌和 Windows 标题栏颜色。

两个 Endfield 示例使用项目内置的 Saira 和同一套 JSON 渲染规则。设计参考为 [endfield-ui-skill](https://github.com/hhikr/endfield-ui-skill)。
