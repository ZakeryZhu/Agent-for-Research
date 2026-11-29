# 开发与打包

后端代码位于 `backend/src`，Zotero 界面位于 `plugin`，联网检索扩展位于 `browser-extension`。三者的发行版本记录在 `versions.json`。

使用 Python 3.12 建立虚拟环境后，从仓库根目录安装 `./backend[test]`。开发时可将环境变量 `ZRA_HOME` 指向专用的绝对路径。运行 `python -m pytest tests --import-mode=prepend` 执行 Python 回归，运行 `python scripts/build.py --plugin-only` 在 `dist` 中生成 Zotero 插件。

Mac 完整包使用 arm64 Python 和对应的依赖。Windows 完整包使用 x64 便携运行环境。各平台的准备步骤、平台限制和发布附件见 [Mac 构建说明](MACOS.md)、[Windows 构建说明](WINDOWS_BUILD.md) 和 [发布说明](GITHUB_RELEASE.md)。
