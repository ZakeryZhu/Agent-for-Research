"""Compatibility entry point for the optional developer UI."""

from .presentation import (
    display_status as display_status,
    queue_pdf_uploads as queue_pdf_uploads,
    format_agent_answer as format_agent_answer,
    format_work_log as format_work_log,
    format_response as format_response,
)

from .debug_ui import APP_CSS as APP_CSS, build_app as build_app


def main() -> None:
    from .serve import main as serve

    serve(open_browser=True)


if __name__ == "__main__":
    main()
