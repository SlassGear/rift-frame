# 发布

代理按本页执行。用户说「发布」就是授权下面全部步骤：GitHub Release、离线包、夸克和百度网盘、官网，不用逐步再问。用户指定了范围（例如只出测试版、先不更新官网）时，以用户说的为准。

**先问用户**：没说发正式版还是 Pre-release；发布说明要宣称没验证过的能力；要重启服务器上的 Caddy；要删除或替换已经公开的文件。

版本号按语义化版本：有新功能升次版本，只修问题升修订号。

## 1. 准备

1. 确认 `main` 是最新的，要发布的 PR 都已合并。从 `git log <上个标签>..origin/main` 整理发布内容。
2. 改过 `src/`、`desktop/` 或锁文件，先在 `main` 上跑过 Python 测试和桌面 e2e。1024×768 也要跑，见[项目笔记](agent-project-notes.md)。
3. 改过 tela 引擎或 H3 流程，先在 NVIDIA 显卡上从应用里完整生成一段，包括 ToonOut。
4. 看 kakunouko 有没有未带上的修复。要换版本时，`desktop/kit.lock.json`、`desktop/package.json`、`desktop/package-lock.json`、`pyproject.toml`、`desktop/locks/cpu.in` 和 `cpu.txt` 一起换。
5. 在 worktree 里从 `origin/main` 建分支 `release/desktop-studio-v<主>.<次>`，执行 `python desktop/release.py bump <版本>`，提交为 `chore(release): <版本>`。

## 2. 构建

1. 用英文写发布说明：先一句话概括，再列用户能感受到的变化，最后写 GPU 运行包和权重是否需要重新下载。从 0.14.1 升上来的第一版还要写明：0.14.1 不检查四个必需权重的大小，大小不对的文件现在会显示已损坏，要换成正确的文件或重新下载；想装回 0.14.1 可以直接装，它自己的设置、运行包和权重都没动过，但看不到新版下载到别处、或移动过位置的内容；升级后先打开一次 Rift Frame，再到格纳库下载，否则旧内容会重下。没在真机上验证的能力写明 Beta 和未验证的范围。格式参考上一版。
2. 推送发布分支，再建草稿，目标必须是**完整的提交 SHA**：

   ```bash
   gh release create v<版本> --draft --target "$(git rev-parse HEAD)" --title "Rift Frame <版本>" --notes-file <说明>
   ```

   推送会触发 `desktop.yml`，两个平台各约 25–45 分钟。只有草稿目标等于所构建的提交时才上传资产。补了提交就要用 `gh release edit --target` 更新草稿，再等新的构建。
3. 构建失败先看日志找原因，不要直接重跑。

## 3. 公开

1. 两个平台都成功后核对草稿：3 个安装包、Windows `.blockmap`、两份 `SHA256SUMS`。只看文件是否齐全，不用再核对 SHA-256。
2. `components.json` 里 GPU 运行包、RTX 20 系的 tela 库和 FFmpeg 指向的 Release 必须已经公开。它们的文件不能重新构建或替换，因为校验值写在应用里。升级 tela 时先用 `tela-rtx20.yml` 构建，在新标签下另建一个 Pre-release。换了运行包、tela 或 FFmpeg 的版本，先把文件原样传到清单里的 ModelScope 地址，150 MB 以内的再传到 slassgear.com。然后运行 `python desktop/verify_sources.py`，它用范围请求核对每个下载地址能否访问、大小是否正确。
3. `gh release edit v<版本> --draft=false --latest`。Pre-release 改用 `--prerelease --latest=false`，并跳过第 4、5 步。
4. 发布分支开 PR，用 **merge commit** 合回 `main`，让标签留在主线历史里，然后删除远端分支。
5. 在 `main` 上手动运行 `verify-desktop.yml`。它照应用的方式安装固定版本的 GPU 运行包，不用改文件。

## 4. 离线包和网盘

1. 制作 Windows 离线文件夹：

   ```bash
   python desktop/release.py offline --models <上一版离线包>/rift-frame-offline/models --output ~/offline-bundles/rift-frame/<版本>/rift-frame-offline-<版本>-windows
   ```

   脚本下载安装包和 `components.json` 里的全部内容，`--models` 里已有的权重用硬链接，不重复占空间，但会完整读一遍校验。中断后用同一个 `--output` 重跑会接着做。结尾打印的文件数和字节数用来核对上传。
2. 用本版代码导入一次，确认 JSON 可用、权重齐全。
3. 请夸克助手上传：`magi-dock ask quark "…"`。写明本地路径、文件数、总字节数、相对上一版哪些文件变了（没变的可以在网盘内复制，不用重传），并要求放进长期分享「Rift Frame ｜ 游戏角色动画工坊 ｜ 持续更新」的子文件夹 `rift-frame-offline-<版本>-windows`，不新建分享，传完核对数量和大小。
4. 请百度助手上传同一个文件夹：`magi-dock ask baidu-netdisk "…"`。要写明的内容和核对方式与夸克相同，长期分享同名。权重原样上传，不分卷。
5. 上一版的本地离线包先保留，由用户决定何时删除。

## 5. 官网

在 `slassgear-home` 仓库操作：

1. `content/downloads.json` 的 `h3-character-studio`：改版本、标签、资产名和离线包说明，在说明列表里加一条以 `<版本>：` 开头的中文更新说明。0.15.1 及更早版本的新版本提示会读这一条。
2. `node scripts/build.mjs --refresh`，`node scripts/release-records.mjs hash` 算出 SHA-512，再运行 `node scripts/site-files.mjs upload`，由服务器直接从 GitHub 下载安装包到本站直链。更新记录 `downloads/rift-frame/release.json` 由构建生成，部署后格纳库和应用内更新（0.15.2 起）就会向用户提供新版。
3. 先 `git fetch` 并基于最新的 `origin/main` 重建，再提交、推送、运行 `bash scripts/deploy.sh`。其他工具的会话也会改这个站点，用 `magi-dock sessions` 看有没有人正在部署。
4. 核对线上：`latest.json` 和 `downloads/rift-frame/release.json` 都是新版本；三个本站直链能下载，大小和 Release 一致。
5. 网盘还没传完时，可以先更新安装包，离线包那一项写明哪个网盘正在上传、暂用联网补齐，传完再改。
6. 两个网盘都核对无误、官网也指向新版后，请两个助手删除旧版的 `rift-frame-offline-<旧版本>-windows` 子文件夹。只删子文件夹，删掉总文件夹会让分享链接失效。助手会在自己的会话里请用户确认，删完要再核对一次新版。

## 更新 GPU 运行包

运行包独立发布，应用更新时用户不用重新下载它。只有改了 `desktop/locks/runtime-*.txt` 或固定的 ComfyUI、BiRefNet 提交时才做，并先于应用发版：

1. 手动运行 `runtime.yml`，填下一个号码（比 `components.json` 里 `comfy-runtime-cu130` 的 `version` 大一）。它建草稿 `runtime-<号>`，构建两个平台的包，照应用的方式安装并在 CPU 上启动，再上传。
2. 核对草稿有两个平台的分卷、JSON 和 `SHA256SUMS`，然后 `gh release edit runtime-<号> --draft=false --latest=false`。公开后不能替换。
3. 把分卷原样传到 JSON 里的 ModelScope 地址，用 JSON 的内容替换 `components.json` 里对应平台的条目，在 NVIDIA 显卡上从应用里完整生成一段，再合并。其他 SG 工具固定的是同一个运行包，要一起换时在各自仓库改；没换的工具继续用旧的那份，两份会同时占用磁盘。

## 格纳库

格纳库在应用第一次打开前，从安装包的 `resources/studio/source/rift_frame/data/components.json` 读组件清单（0.15.0 起），功能名称取自其中的 `title`。这个位置写在 kakunouko 仓库的 `launcher/catalog.json`；要移动文件，先让格纳库发一版能读两处的。

## 6. 收尾

- 清理本次的 worktree 和 `~/agent-tmp` 里自己的文件，`~/agent-tmp/rift-frame/release/` 下的下载缓存也删掉。
- 向用户说明发布了什么、实际验证了什么、哪些没有验证。
- 流程有变化就在同一次发布里更新本页。
