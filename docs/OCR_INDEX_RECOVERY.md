# Recover disk space after OCR / 回收旧版 OCR 索引空间

[English](#english) · [中文说明](#中文说明)

## English

Install [0.3.68](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.68) or later to stop repeated full-document writes during OCR. For most users that is enough. Upgrading leaves existing databases intact. The steps below are optional for a large **corpus/metadata.sqlite3**. They do not shrink the separate **pages** cache or the vector store.

1. If disk space is low, pause document OCR first. Allow active tasks to finish. Close Zotero and any connected clients and wait for the local runtime to stop. If unsure, restart the computer and leave Zotero closed. Back up the entire profile to a private location, preferably on another drive. Never post databases, keys or PDFs to an issue.
2. Run the commands below on the offline profile. The first command lists profiles. Substitute the correct directory name for `PROFILE`. The tool opens existing databases read-only. It reports the index size, the number of unused editions and their chunk count. These counts do not predict exact savings. If the count is zero, stop here.
3. Optionally run the line with `--output` to create a separate copy on a local NTFS or APFS volume with space for the retained data and temporary files. Use a new, private filename outside the profile. The tool checks the copy's integrity, foreign keys, chunk counts and keyword index. It never installs the copy. Keep the application closed throughout.
4. Compare `copy_bytes` and `index_bytes`. If there is no useful saving, keep the original. To use a smaller copy, first verify the backup and ensure the profile has stayed offline and unchanged. If a nonempty `metadata.sqlite3-wal` or `metadata.sqlite3-journal` exists, stop and seek help. Move the original `metadata.sqlite3` and any matching sidecars together to an empty backup directory outside the profile. Place the verified copy at `corpus/metadata.sqlite3`. Never mix files from different snapshots. If you reopened Zotero, start over with a fresh copy.
5. Reopen Zotero, check keyword search, a recent PDF and citations from old conversations. Retain the backup until verified. A backup on the same drive still uses space. To roll back, close the application and runtime and restore the complete offline profile backup. This restores the state at backup time.

### Windows · PowerShell

```powershell
$root = Join-Path $env:LOCALAPPDATA "ZoteroResearchAgent"
Get-ChildItem "$root\profiles" -Directory
$profileDir = "$root\profiles\PROFILE"
$runtimeDir = "$root\runtimes\0.3.68"
$python = "$runtimeDir\.runtime\python.exe"
$tool = "$runtimeDir\backend\src\thesis_rag\index_maintenance.py"
& $python -I -B $tool $profileDir
```

```powershell
& $python -I -B $tool $profileDir --output "$env:USERPROFILE\metadata-recovered.sqlite3"
```

### macOS · Terminal

```sh
root="$HOME/Library/Application Support/ZoteroResearchAgent"
ls "$root/profiles"
profile="$root/profiles/PROFILE"
resources="$root/runtimes/0.3.68.app/Contents/Resources"
python="$resources/runtime/bin/python3.12"
tool="$resources/backend/src/thesis_rag/index_maintenance.py"
"$python" -I -B "$tool" "$profile"
```

```sh
"$python" -I -B "$tool" "$profile" --output "$HOME/metadata-recovered.sqlite3"
```

For a custom installation, use the actual data home and runtime paths. The script ships in both runtime archives. It can also run from this source tree with Python 3.12 and SQLite FTS5. Missing databases, incompatible schemas or a detected concurrent write can prevent recovery. Keep the original and report only the error type and redacted counts.

### What the tool keeps

A candidate must precede a complete, active OCR edition of the same path and PDF digest. The tool keeps registered versions, every attachment pointer including quick text, keyword and vector references, document IDs found in task scopes, history, evidence and checkpoints, ingestion jobs and Chroma IDs. An old edition may therefore remain even when its PDF is unchanged. The tool copies retained chunks and page mappings intact and rebuilds keyword search from their saved entries. It makes no calls to models or cloud OCR.

## 中文说明

先升级到 [0.3.68](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.68) 或更新版本，避免 OCR 逐页重复写入整篇文献。多数用户升级即可。旧库不会自动缩小。以下操作可选，仅用于过大的 **corpus/metadata.sqlite3**。独立的 **pages** 页面缓存和向量库不在此次回收范围内。

1. 磁盘空间不足时先暂停「文献 OCR」。等任务结束，退出 Zotero 和已连接的客户端，等本地运行组件停止。不确定时可重启电脑，暂时不要打开 Zotero。将整个配置目录备份到安全的位置，建议使用另一块磁盘。请勿公开上传数据库、密钥或 PDF。
2. 按系统选择上方 [Windows](#windows--powershell) 或 [macOS](#macos--terminal) 命令。先列出配置目录，将 `PROFILE` 换成实际目录名，运行第一段命令。自定义安装请替换数据和运行组件路径。工具以只读方式统计原库大小、可回收的旧版本数和文本块数。数量为零时无需继续。
3. 确认后再运行带 `--output` 的第二段命令，在配置目录外生成独立副本。可将输出路径改到空间充足的本地 NTFS 或 APFS 磁盘，预留副本及临时文件所需空间。工具会校验完整性、外键、文本块数量和关键词索引，不覆盖原库。操作期间保持 Zotero 和本地组件关闭。
4. 比较副本的 `copy_bytes` 与原库的 `index_bytes`。如果节省很少，可以继续用原库。如需替换，先确认备份完整，期间配置目录没有被使用。若存在非空的 `metadata.sqlite3-wal` 或 `metadata.sqlite3-journal`，请停止操作。将原来的 `metadata.sqlite3` 及其同名附属文件一同移到配置目录外的空备份目录，把副本放到 `corpus/metadata.sqlite3`。不要混用新旧文件。若途中重新打开过 Zotero，需要重新生成副本。
5. 打开 Zotero，验证关键词搜索、最近的 PDF 和历史聊天引用。确认前保留备份。备份在同一块磁盘上仍会占用空间。如需回退，先退出 Zotero 和本地组件，再整体恢复离线备份。回退会恢复到备份时的状态。

工具只考虑同一路径、同一 PDF 哈希下早于当前完整 OCR 结果的旧版本。仍被附件、快速读取、关键词、向量、版本登记、任务快照、历史引用或入库任务使用的记录都会保留。工具不会重新运行 OCR 或调用模型。遇到错误请保留原库，仅反馈脱敏的错误类型与统计数字。
