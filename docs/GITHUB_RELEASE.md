# GitHub 发布步骤

目标仓库：[ZakeryZhu/Agent-for-Research](https://github.com/ZakeryZhu/Agent-for-Research)。**Code 放可公开源码；Releases 放用户安装用的完整运行包、XPI 和校验值。** 向仓库上传源码不会自动生成能安装的应用，GitHub 自动提供的 `Source code` 也不包含 Python 运行环境。

## 1. 提交公开源码

把经过检查的后端、插件、浏览器扩展、测试、构建脚本、文档及原有 `LICENSE` 提交到仓库。不要把开发工作区整体上传；`outputs`、个人 Zotero 文库、运行数据、聊天数据库、日志、API Key、配对 token、浏览器 profile 和个人截图不属于公开源码。

保留合成测试材料及第三方许可证声明。确保 `versions.json` 与实际组件一致：后端 0.3.51、Zotero 插件 0.3.34、浏览器扩展 0.2.2。源码文件清单与校验值应由最终公开树重新生成，不能继续使用旧树的校验结果。

## 2. 准备发行附件

附件采用以下名称。Windows 尚未完成实机验收，必须保留这一说明；若本次不提供 Windows 包，应从 Release 正文的可用下载清单中移除它。

| 附件 | 内容 |
| --- | --- |
| `Agent-for-Research-0.3.51-macOS-arm64.zip` | Apple Silicon Mac 应用、配套 XPI、安装说明与必要许可证 |
| `Agent-for-Research-0.3.51-Windows-x64.zip` | Windows x64 完整便携运行环境、启动组件、配套 XPI、安装说明与必要许可证 |
| `zotero-research-agent-0.3.34.xpi` | Zotero 界面插件 |
| `Agent-for-Research-browser-extension-0.2.2.zip` | 可选浏览器扩展 |
| `Agent-for-Research-0.3.51-source.zip` | 可选：公开源码的完整副本，不包含运行时和私人数据 |
| `SHA256SUMS.txt` | 最终上传附件的 SHA-256 值 |

完成归档后再计算校验值；不要随后修改文件而沿用原校验值。Mac 使用 `shasum -a 256 <文件>`，Windows PowerShell 使用 `Get-FileHash <文件> -Algorithm SHA256`。至少将完整运行包解压到独立目录进行启动检查，再核对 XPI 和扩展内的版本号。

## 3. 建立 Release

1. 在仓库打开 **Releases → Draft a new release**。
2. 创建标签 **v0.3.51**，指向本次最终源码提交；发布标题填写 **Agent for Research 0.3.51**。
3. 使用 [本版更新说明](RELEASE_NOTES_0.3.51.md) 填写正文。保留 Mac 签名/公证现状、Windows 未实机验收和联网已知限制；不要写成全平台均已验证。
4. 上传上表中实际准备并验证的附件及 `SHA256SUMS.txt`。确认所有上传完成，再点 **Publish release**；未准备完可先保存草稿。
5. 发布后打开 [v0.3.51 页面](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.51)，从下载链接取回附件，核对大小、SHA-256、解压内容和安装说明。

在 Publish 完成前，文件只存在于本地或草稿中，不能对用户说“已上线”。本仓库目前没有自动构建和发布完整运行包的 GitHub 工作流。

## 4. 后续版本

每次发布使用新标签和对应版本附件，保留上一版供回退。修改源代码后重新执行相应测试并重建校验文件。Windows 验收完成后，补充机器环境、安装与业务测试结果，不能只把 README 中的限制文字删除。

当前插件的自动更新地址尚未部署，用户通过 Release 手动安装更新。要启用自动更新，需另行配置真实更新清单、插件下载地址和相关验证；建立 GitHub 仓库本身不会启用自动更新。
