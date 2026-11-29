# Agent artwork

The project owner supplied `agent-source.jpeg` for use as the Agent icon on
2026-11-26. The generated icons retain the complete square image.

To regenerate on macOS using the project's Python environment, Pillow, and the
system `sips` / `iconutil` tools:

```sh
.venv/bin/python scripts/build_brand_icons.py
```

The script produces the PNG sizes declared in the Zotero and browser manifests,
`agent.icns` for the macOS bundle, and a multi-resolution `agent.ico` for the
Windows launcher. Windows packaging uses these generated files directly.

The macOS bundle and Windows launcher builders reference these icons. The
Zotero entry buttons and chat header also use the same supplied artwork.
