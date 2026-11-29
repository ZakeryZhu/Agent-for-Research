# Windows 运行组件构建

本页是维护者的 Windows 本机构建步骤。0.3.51 的本轮开发与验收在 Apple Silicon Mac 完成；在 Mac 上重新组合 Windows 文件或通过打包测试，不等于已在 Windows 启动、安装或完成真实问答。发布附件中的平台验证说明优先于旧版本测试记录。

## 构建前准备

在 Windows x64 机器上解压完整源码，使用独立的构建目录。此脚本需要已有、经过验证的 Python 3.12 x64 便携运行环境，位于工程根目录 `.runtime`，而不是把本机 `.venv` 改名。

应至少具有：

- `.runtime/python.exe`、`.runtime/pythonw.exe`、`.runtime/python312.dll`、标准库与依赖。
- `.runtime/python312._pth` 内使用相对路径，包含 `Lib/site-packages`、`../backend/src` 和 `import site`。
- `C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe`，用于编译项目内的 C# 启动器和浏览器连接 Host。
- `versions.json` 与后端、Zotero 插件、浏览器扩展的版本一致。

`backend/requirements-windows-lock.txt` 是历史依赖记录，含重复冲突项（例如 setuptools 和 torch），不能直接当作已验证的全新环境安装锁。若从零准备运行环境，应先在 Windows 从实际验证的运行环境生成每个发行包只有一个版本的清单，确认 CPU/GPU Torch 选择，再运行导入、打包、启动及业务测试；不要任意挑一个冲突版本来宣称完成复现。本轮没有修改这些依赖版本。

## 先构建暂存目录，再验收

在项目根目录的 PowerShell 执行：

```powershell
.\.runtime\python.exe scripts\build.py --stage-only
.\.runtime\python.exe scripts\portable_smoke.py
```

第一步生成 `work/runtime-stage`。第二步在独立的 `work/portable-data` 目录启动组件，验证主要依赖导入、身份校验、会话持久化和后端重启；不请求云端模型，也不使用个人文库。结果写入 `dist/release-validation.json`，其中 `passed` 必须为 `true`。

随后在 Windows 的 Zotero 中完成插件、PDF 读取、研究回答和可选浏览器连接检查。保留该机器的测试结果和依赖版本；本页的命令本身不是测试通过证据。

## 生成发布文件

确认上述结果后执行：

```powershell
.\.runtime\python.exe scripts\build.py --from-stage
```

0.3.51 的输出为：

- `dist/zra-windows-x64-0.3.51.zip`：完整 Windows 运行组件，归档版本取后端版本。
- `dist/zotero-research-agent-0.3.34.xpi`：Zotero 插件，保留组件自己的版本。
- `dist/Agent-for-Research-0.3.51-source.zip`：共用源码与新的 SHA-256 清单。

`--from-stage` 复用暂存的 `.runtime`；构建脚本仍会重新生成启动器并复制源码，因此两次命令之间不得修改源码或依赖。生成后需将 ZIP 解压到另一个普通目录，再验证便携启动和配套 XPI。只有新的 Windows 实测完成后，才能把验证说明更新为该版本的 Windows 通过结果。

仅打包插件可使用 `python scripts/build.py --plugin-only`，此操作不需要 Windows 编译器，也不能替代运行组件。

本仓库没有自动发布 GitHub Release 的工作流。源代码放仓库 Code，运行组件、XPI 和校验文件作为 Release 附件；具体操作见 [GitHub 发布说明](GITHUB_RELEASE.md)。
