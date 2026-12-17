"""Read-only application discovery cannot become arbitrary PowerShell consent."""

import pytest

from test_client_actions import command, choose, unexpected
from zotero_research.client_actions import command_action
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_interaction import acp_permission

QUERY = (
    "Get-Process chrome -ErrorAction SilentlyContinue | "
    "Where-Object { $_.MainWindowTitle } | Select-Object Id, MainWindowTitle"
)


@pytest.mark.parametrize("client", ["codex", "claude", "antigravity", "deepseek"])
@pytest.mark.parametrize("mode", ["auto", "full"])
def test_read_process_query_does_not_prompt_again(client, mode):
    for text in (
        QUERY,
        "Get-Process -Name chrome,msedge | Select-Object Id,ProcessName",
        QUERY,
    ):
        assert command(client, TurnPermissions(mode), text, unexpected) == "accept"


@pytest.mark.parametrize("client", ["codex", "claude", "antigravity", "deepseek"])
def test_ask_mode_still_requests_the_users_decision(client):
    seen = []
    decline = "no" if client in ("antigravity", "deepseek") else "reject"
    assert (
        command(client, TurnPermissions("ask"), QUERY, choose(decline, seen))
        == "decline"
    )
    assert len(seen) == 1


@pytest.mark.parametrize("mode", ["auto", "full"])
def test_deepseek_pwsh_uses_the_same_permission_for_repeated_calls(mode):
    for i in range(3):
        call_id = str(i)
        result = acp_permission(
            {
                "toolCall": {"toolCallId": call_id},
                "options": [
                    {"optionId": "yes", "kind": "allow_once", "name": "Allow"},
                    {"optionId": "no", "kind": "reject_once", "name": "Deny"},
                ],
            },
            unexpected,
            {
                call_id: {
                    "toolCallId": call_id,
                    "title": "pwsh",
                    "kind": "other",
                    "rawInput": {"command": QUERY},
                }
            },
            TurnPermissions(mode),
        )
        assert result["result"]["outcome"] == {"outcome": "selected", "optionId": "yes"}


@pytest.mark.parametrize(
    "text",
    [
        QUERY + "; Stop-Process -Name chrome",
        QUERY + "\nRemove-Item test.txt",
        QUERY + " | Invoke-Expression",
        "Get-Process chrome | Stop-Process",
        "Get-Process chrome | Select-Object @{n='x';e={Remove-Item test.txt}}",
        "Get-Process chrome | Where-Object { $_.MainWindowTitle; Stop-Process chrome }",
        "Get-Process $(Remove-Item test.txt)",
        "Get-Process *",
        "Get-Process chrome | Select-Object *",
        "Get-Process chrome -ComputerName remote",
        "Get-Process chrome > processes.txt",
        "Get-Process chrome | ForEach-Object { $_.Kill() }",
        "Get-Process chrome | Select-Object Modules",
        "Get-Process chrome -ErrorVariable private",
        "Get-Process chrome | ConvertTo-Json -Depth 9",
    ],
)
def test_process_discovery_never_covers_other_operations(text):
    assert command_action(text) is None
