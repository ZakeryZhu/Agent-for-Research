# Back up, upgrade and uninstall

The data directory is `%LOCALAPPDATA%\ZoteroResearchAgent` on Windows and `~/Library/Application Support/ZoteroResearchAgent` on macOS. An absolute `ZRA_HOME` can override the default. Each Zotero profile uses its own namespace in `profiles/<namespace>/`.

## Back up or migrate

1. Finish active tasks or stop them, close Zotero, then stop this plugin's native service. Closing the Zotero window can leave the independent service running. Developers can check the PID in `endpoint.json` to identify the correct process.
2. Back up the whole data directory and the Zotero profile and library. Include SQLite WAL files if present. Preserve the Zotero preference `extensions.zra.namespace` together with the matching profile directory so the conversation history can be reopened.
3. Operating-system credentials are separate. Configure provider keys on the destination computer. A migration between major versions or operating systems can also require rebuilding an index.

## Upgrade

Download the new XPI and install it over the existing copy through Zotero's plugin manager. The plugin prepares the compatible runtime automatically. Back up the original data before a migration. When sharing the software, share the official release link. Each user should use their own library, pairing credentials and model connections. [Installation guide](../README.md#install)

## Uninstall

Disable or remove the plugin in Zotero and stop its independent service. Existing research data is retained. After making a backup, you may remove the managed runtime separately. Remove the data directory or operating-system credentials only if you also intend to delete those records. Zotero's original attachments are managed by Zotero. [Data and privacy](PRIVACY.md)
