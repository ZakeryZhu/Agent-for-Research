from __future__ import annotations

import argparse
import json


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="博士论文研究系统")
    sub = parser.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="由 Agent 自主处理研究问题")
    ask.add_argument("question")
    ask.add_argument(
        "--agent-model", choices=["deepseek-v4-pro", "deepseek-flash"], default=None
    )
    sub.add_parser("list", help="列出历史任务")
    task = sub.add_parser("task", help="查看任务记录")
    task.add_argument("task_id")
    debug = sub.add_parser("debug", help="导出检索诊断和模型输入组成到标准输出")
    debug.add_argument("task_id")
    records = sub.add_parser("records", help="查看持久化研究发现及待核查项")
    records.add_argument("task_id")
    resume = sub.add_parser("resume", help="从中断检查点恢复 Agent 任务")
    resume.add_argument("task_id")
    sub.add_parser("ui", help="启动本地 Gradio 界面")
    args = parser.parse_args(argv)
    if args.command == "ui":
        from .ui import main as launch_ui

        launch_ui()
        return
    from .service import ResearchService

    service = ResearchService()
    if args.command == "ask":
        value = service.ask(args.question, agent_model=args.agent_model)
    elif args.command == "list":
        value = service.list_tasks()
    elif args.command == "resume":
        value = service.resume_task(args.task_id)
    elif args.command == "debug":
        value = [
            e
            for e in service.store.events(args.task_id)
            if e["phase"] == "调试"
            or e["action"] in {"三路候选发现", "模型调用", "请求用量未知"}
        ]
    elif args.command == "records":
        with service.store.connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='task_research_records'"
            ).fetchone()
            row = (
                conn.execute(
                    "SELECT version,payload FROM task_research_records WHERE task_id=?",
                    (args.task_id,),
                ).fetchone()
                if exists
                else None
            )
        value = dict(version=row[0], **json.loads(row[1])) if row else {}
    else:
        value = service.get_task(args.task_id)
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
