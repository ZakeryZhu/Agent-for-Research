"""Prepare an unpublished release at the checked commit; never publish it."""

import json
import os
import subprocess

from assemble_release import ROOT, REPOSITORY, versions


def main():
    version = versions(ROOT)["backend"]
    tag = "v" + version
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    releases = json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/{REPOSITORY}/releases?per_page=100"], text=True
        )
    )
    existing = next(
        (release for release in releases if release["tag_name"] == tag), None
    )
    if existing:
        if not existing["draft"]:
            raise ValueError("Refusing to overwrite a published release")
        subprocess.run(
            ["gh", "release", "edit", tag, "--repo", REPOSITORY, "--target", commit],
            check=True,
        )
    else:
        subprocess.run(
            [
                "gh",
                "release",
                "create",
                tag,
                "--repo",
                REPOSITORY,
                "--target",
                commit,
                "--draft",
                "--title",
                "Agent for Research " + version,
                "--notes-file",
                str(ROOT / "docs/release-notes" / f"{version}.md"),
            ],
            check=True,
        )
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as output:
        output.write(f"tag={tag}\nversion={version}\n")
    print("Prepared draft " + tag + " at " + commit)


if __name__ == "__main__":
    main()
