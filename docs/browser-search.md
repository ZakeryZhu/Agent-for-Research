# Connect Chrome or Edge for literature search

The browser extension lets the agent use a signed-in browser for Web of Science (WoS), CNKI and supported publisher pages. Reading local PDFs only requires the Zotero plugin. Public web search through TinyFish can be used independently.

## Install the optional extension

1. In Zotero, open **Settings → Agent for Research → Online literature search**. In the browser extension section, click the button that prepares and opens the extension folder. It registers the native connection and opens a folder named `browser-extension`. On macOS this is an ordinary folder under `~/Agent for Research/`. The full path for your computer appears below the button.
2. Click the puzzle-piece **Extensions** icon in Chrome or Edge and choose **Manage extensions**. Turn on **Developer mode** and click **Load unpacked**.
3. In the folder picker, choose **the exact folder opened in step 1**, then click **Select** or **Select Folder**. It directly contains `manifest.json`. If the picker opens elsewhere, copy the full path from Zotero. In the Mac folder picker press **Command–Shift–G**, paste the path, press Return and select the folder.
4. Open **Zotero Research Agent Browser** from the browser's extension list. Click the button to authorize and connect the browser, then confirm the browser prompt. In Zotero, refresh the browser connection and check that the browser shows **Connected**.

Set up each browser you plan to use once. Leave its extension folder in place. New tabs, a browser restart or a backend restart reuse its existing authorization. A manual disconnect persists until you reconnect. If you already have a working connection, continue using its existing folder. [Chrome extension installation](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world) · [Edge extension installation](https://learn.microsoft.com/en-us/microsoft-edge/extensions/getting-started/extension-sideloading)

## Search and read

Enable **online search** in the chat and name a site. For example, ask “Search Web of Science for rhetoric and summarize three abstracts,” or ask for CNKI publications on a specific topic. A task can search both sites, retaining separate page positions and a shared source list. You can also provide a known article URL. Leave the site unspecified to use public web search.

The agent reuses or opens the target site's search tab and a separate reading tab. One task uses a tab at a time. Search and pagination retain their positions. WoS sometimes delays rendering in the background, so its browser window or tab can come to the front. Signing in, confirming a CAPTCHA and institutional access take place in the browser. A disconnected or unavailable target is reported in the task. The search does not silently switch to another browser or to another provider. Waiting is bounded by the task's time limit.

WoS Smart Search, Basic/Fielded Search and CNKI results support search and pagination. The extension waits for the actual records to load and reports a partially loaded page. A result can include a title, authors, year, an abstract or publisher HTML, depending on what the page exposes. Search snippets, abstract previews and paragraphs actually read are recorded separately. Some sites omit metadata or full text even for logged-in users. Paid PDFs are not downloaded automatically. A PDF or CAJ page without readable text can be added to Zotero through the user's normal access for local PDF processing.

## Data and access

The bridge connects to the local service through native messaging. Its pairing token stays local. It carries out predefined search, next-page, open-record and read operations on the target site and retrieved source URLs. Webpage text is research material. The bridge does not execute scripts or selectors supplied by a model, read passwords or cookies, export browser storage, or send the browser's signed-in state to TinyFish.

The browser grants access to HTTPS sites. Internal services, browser settings pages and private windows are excluded. Unrequested page contents are not sent to the model. Relevant records, abstracts and requested text enter the task's context and are recorded as sources. WoS session parameters are removed from links when applicable. [Data and privacy](PRIVACY.md)

## Maintenance

Remove the extension to end browser access. Local Zotero research and TinyFish remain available. Developers can unregister the native host through `zotero_research.browser_install.uninstall()` using the installed runtime. For Windows builds, `scripts/build_browser.py` prepares the manifest and browser host. The development extension's public key stabilizes its ID. A future store distribution must register the verified store extension ID separately.
