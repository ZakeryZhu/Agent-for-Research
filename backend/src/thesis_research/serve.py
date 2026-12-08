"""Run the local Gradio server without opening a browser (desktop launcher owns that)."""

import threading
import webbrowser

import uvicorn

from .workspace import create_app


def main(open_browser: bool = False) -> None:
    app = create_app()
    if open_browser:
        threading.Timer(1, webbrowser.open, args=("http://127.0.0.1:7860/",)).start()
    uvicorn.run(app, host="127.0.0.1", port=7860, log_config=None, access_log=False)


if __name__ == "__main__":
    main()
