# 仓颉字幕 · 内置开源字体清单（v0.3）

内置 7 款字体全部采用 **SIL Open Font License 1.1**，允许免费使用、复制、合并、发布与商业使用；许可原文保存在本目录 `licenses/` 下（思源黑体/思源宋体见 `../FONT-LICENSE.txt`）。字体文件均未修改。

| 字体文件 | 字体家族 | 许可 | 来源 | 许可原文 |
|---|---|---|---|---|
| `NotoSansSC-VF.ttf` | 思源黑体 / Noto Sans SC | OFL-1.1 | Google Noto Fonts / Adobe Source Han Sans | 内置已有（FONT-LICENSE.txt） |
| `NotoSerifSC-VF.ttf` | 思源宋体 / Noto Serif SC | OFL-1.1 | Google Noto Fonts / Adobe Source Han Serif | 内置已有（FONT-LICENSE.txt） |
| `LXGWWenKai-Regular.ttf` | 霞鹜文楷 / LXGW WenKai | OFL-1.1 | npm jiki-fonts@1.0.1 / lxgw-wenkai-regular.ttf（上游 LXGW WenKai v1.520，未修改 TTF） | licenses/LXGWWenKai-OFL.txt |
| `SmileySans-Oblique.ttf` | 得意黑 / Smiley Sans Oblique | OFL-1.1 | npm @fontpkg/smiley-sans@2.0.4 / SmileySans-Oblique.ttf（上游 atelier-anchor/smiley-sans v2.0.1，未修改 TTF） | licenses/SmileySans-LICENSE.txt |
| `ZCOOLXiaoWei-Regular.ttf` | 站酷小薇 / ZCOOL XiaoWei | OFL-1.1 | google/fonts ofl/zcoolxiaowei/ZCOOLXiaoWei-Regular.ttf（jsDelivr） | licenses/zcoolxiaowei-OFL.txt |
| `ZCOOLQingKeHuangYou-Regular.ttf` | 站酷庆科黄油体 / ZCOOL QingKe HuangYou | OFL-1.1 | google/fonts ofl/zcoolqingkehuangyou/ZCOOLQingKeHuangYou-Regular.ttf（jsDelivr） | licenses/zcoolqingkehuangyou-OFL.txt |
| `MaShanZheng-Regular.ttf` | 马善政楷书 / Ma Shan Zheng | OFL-1.1 | google/fonts ofl/mashanzheng/MaShanZheng-Regular.ttf（jsDelivr） | licenses/mashanzheng-OFL.txt |

## SHA-256

- `NotoSansSC-VF.ttf` — `763146584cf0710223441356b4395e279021b0806c196614377a7a0174ae074a`
- `NotoSerifSC-VF.ttf` — `a4aed9985a5916fbf6690456f8732a9fccd517938e353165d4142b4f11a39280`
- `LXGWWenKai-Regular.ttf` — `2d73eea94ad808999d90c0000c239a84a33b09d4bc6ab6c5b8bbf1eda8a7fc8b`
- `SmileySans-Oblique.ttf` — `b447d7e781f08bc95c4c9f23ba71ed2b8ebb639aa7184485c71c4ca5afcd25c4`
- `ZCOOLXiaoWei-Regular.ttf` — `a42b620140f493db42f741351dfbf343c0936d58588ee8004b8b2a218d997ff1`
- `ZCOOLQingKeHuangYou-Regular.ttf` — `54f0c0df4308cd74cd0f2fd3494ae054dbc4a1fd6fa7d71f4807eb4cdd8b4136`
- `MaShanZheng-Regular.ttf` — `6d2546bb189c732a8ca29af9e22457b152387d158aa459e4ac2ce1e51788b7fb`

> 微软雅黑（Microsoft YaHei）为 Windows 系统自带字体，仅作为系统字体选项调用，不随仓颉字幕分发。用户通过设置安装的自定义字体固定保存在软件目录的 `用户字体\` 文件夹中（旧版 `.data/fonts/` 或 `%LOCALAPPDATA%\CangjieSubtitle\data\fonts` 中的自定义字体会在首次启动时自动迁入），随整个软件文件夹独立搬移运行，不引用软件目录外的字体文件，仅在本机软件内使用，版权归字体原作者所有。内置 7 款字体保存在软件目录 `app/renderer/assets/fonts/`，不复制到用户字体目录；设置页的“内置字体文件夹”按钮可直接打开它。

使用说明：导出的 ASS 字幕通过字体家族名引用字体；若把 ASS 发到另一台电脑播放，对方也需要安装相同字体（否则播放器会替换为默认字体）。
