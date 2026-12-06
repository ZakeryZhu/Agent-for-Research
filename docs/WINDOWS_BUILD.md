# Windows runtime

Users install the XPI in Zotero. The plugin downloads the x64 archive, verifies it and extracts it with the system Windows PowerShell and .NET ZIP extractor. It then starts the included launcher in the background. The default data directory is `%LOCALAPPDATA%\ZoteroResearchAgent`. The managed runtime is stored in its `runtimes\0.3.60` subdirectory. Chat data, indexing queues and credentials persist across plugin updates. [User installation guide](../README.md#install)

## Building on Windows

Start with a portable Python 3.12 x64 environment in the project's `.runtime` directory. It must include `python.exe`, `pythonw.exe`, `python312.dll`, the standard library and project dependencies. Its `python312._pth` must include the relative paths to `Lib/site-packages` and `../backend/src`, and enable `import site`. The build uses the .NET Framework 64-bit C# compiler to produce the launcher and browser native host.

The historical Windows dependency inventory includes overlapping package versions. When changing dependencies, capture the concrete versions from the target portable environment and validate its imports. Check that `versions.json` agrees with the component manifests.

From the project root, use PowerShell:

```powershell
.\.runtime\python.exe scripts\build.py --stage-only
.\.runtime\python.exe scripts\portable_smoke.py
.\.runtime\python.exe scripts\build.py --from-stage
```

The smoke test uses a dedicated data directory and exercises imports, authentication and a server restart. The staging build and packaging build should use the same sources and dependencies. For a new runtime release, record the actual archive root, size, SHA-256, launcher digest and runtime manifest digest in the XPI. Test archive extraction into a fresh directory and an update using an existing configuration. To build only the plugin, run `python scripts/build.py --plugin-only`.
