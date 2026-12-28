# Shiori

> Dedicated to Shiori, a yuri enthusiast.

A simple schedule application for HDU.

仓库：<https://github.com/arkerny/shiori>

PS: 理论上来说任何学校的系统都能接进来，改动 newjw 里面的内容即可（可能还需要重写一下该死的 json 和 hdu 的匹配）

### V1

<img width="1470" height="832" alt="图片" src="https://github.com/user-attachments/assets/d7f4fe45-bc61-4b3a-be11-de4822ff02df" />


### V2

<img width="1469" height="832" alt="图片" src="https://github.com/user-attachments/assets/95fade8d-013d-4429-a191-e2f612126423" />


## 如何运行

推荐从源码运行，并使用独立虚拟环境，避免污染系统 Python。

### 1. 确认 Python

需要 Python 3.10+（建议 3.12 / 3.13；本项目发布包使用 Python 3.14.6 构建，Nuitka 对 3.14 仍标记为实验性支持）。

```bash
python3 --version
# Windows: py -3 --version
```

没有 Python 时：

- macOS：`brew install python@3.13`，或从 [python.org](https://www.python.org/downloads/) 安装
- Windows：从 [python.org](https://www.python.org/downloads/) 安装，安装时勾选 “Add python.exe to PATH”
- Debian / Ubuntu：`sudo apt install python3 python3-venv`

### 2. 克隆并创建虚拟环境

macOS / Linux：

```bash
git clone https://github.com/arkerny/shiori.git
cd shiori
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

Windows（PowerShell）：

```powershell
git clone https://github.com/arkerny/shiori.git
cd shiori
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

> PowerShell 若提示禁止运行脚本，可改用 `.venv\Scripts\activate.bat`（cmd），或临时执行 `Set-ExecutionPolicy -Scope Process Bypass`。

确认当前 Python 来自虚拟环境：

```bash
python -c "import sys; print(sys.executable)"
# 应输出 .../shiori/.venv/...
```

首次启动会在 `~/.shiori/` 生成 `config.json`（课程缓存与日志也在这里）。在设置中填入教务系统账号（newjw 或 cas，newjw 优先，失败自动换 cas）和学年学期后即可使用。

### Linux 的 fcitx 中文输入问题

```bash
sudo apt install fcitx5-frontend-qt6
```

查到可以这样解决，可以尝试下，主包没有长期使用的 Linux 桌面环境。

## 自行打包

打包使用 PySide6 自带的 `pyside6-deploy`（底层为 Nuitka），配置在 `pysidedeploy.spec`。

### 1. 准备

在已激活的 `.venv` 中安装打包工具：

```bash
python -m pip install Nuitka==4.1.3
python -m pip show PySide6 Nuitka
```

还需要 C 编译器：

- macOS：`xcode-select --install`
- Windows：安装 Visual Studio Build Tools（勾选“使用 C++ 的桌面开发”）
- Debian / Ubuntu：`sudo apt install build-essential`

### 2. 修改 spec 中的本机路径

`pysidedeploy.spec` 里的 `python_path` 和 `icon` 是作者本机的绝对路径，需要改成你的路径：

```ini
[python]
python_path = /path/to/shiori/.venv/bin/python

[app]
icon = /path/to/shiori/.venv/lib/python3.14/site-packages/PySide6/scripts/deploy_lib/pyside_icon.icns
```

- `python_path` 填 `python -c "import sys; print(sys.executable)"` 的输出；Windows 为 `.venv\Scripts\python.exe`。
- `icon` 是 macOS 图标路径，示例中的 `python3.14` 按你的实际版本替换；Windows / Linux 可删除该行使用默认图标。
- `extra_args` 中的 `--include-package-data=pypinyin`、`--include-package-data=certifi` 不要删除，否则运行期读不到拼音字典和证书。
- spec 当前按 macOS 配置；Windows / Linux 如遇 `--macos-app-name` / `--macos-app-version` 报错，删除这两个参数。

### 3. 构建

在项目根目录、已激活 `.venv` 的情况下执行：

```bash
pyside6-deploy -c pysidedeploy.spec -f
```

- `-c` 指定配置，`-f` 强制重新构建；首次构建需要几分钟。
- macOS 产物为项目根目录下的 `Shiori.app`（pyside6-deploy 在 macOS 上强制 standalone app bundle，`mode = onefile` 只对 Windows / Linux 生效）。
- Windows / Linux 产物为项目根目录下的 `Shiori.exe` / `Shiori`（onefile）。
- 构建后 `pysidedeploy.spec` 可能被工具改写，建议先备份。
- `Shiori.app`、`release/` 等已在 `.gitignore` 中，不要提交构建产物。

### 4. 生成 DMG / ZIP（macOS，可选）

`pyside6-deploy` 只生成 `Shiori.app`；如需与 release 一致的安装包，可自行封装：

```bash
mkdir -p .dmg-stage
ditto Shiori.app .dmg-stage/Shiori.app
ln -s /Applications .dmg-stage/Applications
# 可选：cp 安装说明.txt .dmg-stage/安装说明.txt
hdiutil create -volname "Shiori 1.0.0" -srcfolder .dmg-stage \
  -ov -format UDZO Shiori-1.0.0-macos-arm64.dmg

mkdir -p .zip-stage/Shiori-1.0.0
ditto Shiori.app .zip-stage/Shiori-1.0.0/Shiori.app
ditto -c -k --sequesterRsrc --keepParent .zip-stage/Shiori-1.0.0 \
  Shiori-1.0.0-macos-arm64.zip
```

- `安装说明.txt` 可按需放入；没有就跳过该行。
- macOS 产物为 ad-hoc 签名、未公证；首次打开可能需要在“系统设置 → 隐私与安全性”中允许。

## 如何使用

基本排课流程如下：

1. **配置账号**：在设置对话框中填入教务系统账号（`hdu.newjw` 或 `hdu.cas`）和学年学期（如 `2026` / `1`）。
2. **同步课程池**：点击信息面板中的「更新课程池」按钮，从教务系统在线拉取本学期全部可选课程（任务落实聚合较慢，高峰期可能需要较长时间，请耐心等待）。
3. **勾选课程**：在右侧课程列表中勾选心仪的教学班，左侧课表网格会实时预览周课表、学分统计与时间冲突（冲突课程在信息面板中以红色标出）。
4. **同步个人课表**：点击「更新个人课表」，从教务系统拉取已选课数据；信息面板会自动对比本地勾选与教务实际选课，用不同颜色标注**补选**（本地有、教务无）、**退选**（教务有、本地无）与**冲突**，作为去教务系统操作的清单。
5. **导出课表图片**：课表顶部「导出」下拉选择「导出课表图片」，导出为 PNG 图片。
6. **导出 / 选课发射 KillCourse**：课表顶部「导出」下拉选择「导出 KillCourse 配置」，生成 [HDU-KillCourse](https://github.com/cr4n5/HDU-KillCourse) 可直接导入的 `config.json`：补选课程（本地已选、教务未选）且与当前课表不冲突的写为 `"1"`，退选课程（教务已选、本地未选）写为 `"0"`；配置按先退课再选课排序，冲突的补选课程会跳过并提示。点击下拉中的导出或右侧红色「选课发射」按钮后会弹窗选择抢课开始时间（立即开始或指定北京时间），不再写入设置。设置 → KillCourse 里配置程序目录、User-Agent（留空时由 KillCourse 自动生成）、蹲课和邮件通知；「选课发射」会把配置覆写到该目录的 `config.json`，随后直接启动 KillCourse（支持 Windows / macOS / Linux），并弹出 Shiori 的实时日志窗口；窗口内可打开带访问令牌的配置页面，关闭窗口或点「结束选课」会终止 KillCourse 进程。

> [!WARNING]
> 导出的配置文件包含**明文**的教务系统 / 统一身份认证账号、密码、Cookie 和 SMTP 授权码。KillCourse 导入后会在首次启动时自动加密保存，但导出的文件本身仍是明文，请勿通过聊天、网盘、GitHub 等任何方式分享或上传。导出前程序也会弹出「请勿分享」提醒。

所有配置（课表节次时间、学期周数、列显示、学分上限等）都可在设置对话框中调整，或直接编辑 `~/.shiori/config.json`。

### 复制与撤销

- 课程表、课表、信息面板的右键菜单统一提供六种复制格式：复制课程名 / 课程代码 / 教学班 / 课程名+课程代码 / 老师+课程名 / 老师+课程名+教学班。多门课的字段组合按「一行一门课、字段间空格」输出。
- 课表中同一时段有多门课时，每门课提供独立的复制子菜单，并保留「复制全部（课程名 / 教学班）」。
- 三个区域都支持「撤销更改」：把该课程（或该行/该格涉及的课程）恢复为教务系统已选状态；信息面板右侧的「撤销所有更改」会先在后台拉取最新个人课表（状态栏显示「拉取中」），成功后整体恢复为教务系统当前已选课状态，执行前二次确认。
- 同一时段多门课在课表格内按完整字号显示（空闲周、课程名、教师、教学班、地点），课程之间空一行；为容纳内容，整张课表会按最高需求统一增加行高。空闲周的数字显示为 `1-6`、`2 4 6 8` 等，数字后不加“周”字，保留高亮。格内文字统一使用该格配色的前景色。

## 搜索语法

课程列表顶部的搜索框支持按任意信息过滤，并有简单的组合语法（优先级 `!` > `|` > 空格，即 **非 > 或 > 且**）：

| 语法 | 含义 | 示例 |
| --- | --- | --- |
| 空格 | 且（AND） | `计算机网络 肖周芳` = 同时包含「计算机网络」与「肖周芳」 |
| `\|` | 或（OR），仅对**时间/教师**字段生效 | `肖周\|王晓` = 教师为「肖周」或「王晓」 |
| `!` | 非（NOT），仅对**课程名/教师(含工号)/时间/校区**生效 | `!肖周芳`、`!下沙`、`!1-2节` |

各字段的匹配方式不同：

- **课程名 / 开课学院**：子序列匹配，支持简写——`计网` → 「计算机网络」、`计院` → 「计算机学院」。
- **教师姓名**：中文模糊包含（`肖周` 匹配「肖周芳」），并支持拼音首字母缩写（前缀严格：「肖周芳」→ `xzf`，`xz` 命中、`xf` 不命中）；多位教师任一命中即可。
- **教师工号 / 课程代码 / 学分**：全文匹配（大小写不敏感），多工号（如 `01034,41015`）拆开后逐个匹配。
- **教学班名称**：有无学年学期前缀均可——`A0100591-01` 与 `(2026-2027-1)-A0100591-01` 互为可搜。
- **教学班组成**：按分号拆分后对单个班级号全文匹配。
- **上课时间**：「星期」与「周」归一后包含匹配——`周一` 可命中「星期一第1-2节」。
- **校区**：模糊包含。

以上核心字段即使列被隐藏也参与搜索；其余字段仅当列可见时参与。搜索框置空时已选课程置顶显示。

## 致谢

newjw 教务系统对接功能由 [HDU-KillCourse](https://github.com/cr4n5/HDU-KillCourse) 重写得到，感谢作者。

## 关于开发

欢迎提 issue，精美的 UI 和部分繁杂的逻辑的程序是 vibe 的（但 100% 人工 Review），其余（极小部分）为手写~

本项目开发于 macOS，会优先保证在 macOS 下的可用性，对于 UI 的一些神奇 bug 可能不会修复，见谅。如有条件可以来提 pr。
