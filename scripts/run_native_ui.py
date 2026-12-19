"""Launch only a fresh Zotero profile against a synthetic loopback UI fixture."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import zipfile

stage = Path(__file__).resolve().parents[1]
test_root = Path(
    os.environ.get("ZRA_UI_TEST_ROOT") or stage / "work" / "chat-ui-acceptance"
).resolve()
zotero = Path(
    os.environ.get("ZRA_UI_ZOTERO")
    or (
        "/Applications/Zotero.app/Contents/MacOS/zotero"
        if sys.platform == "darwin"
        else "D:/zotero/zotero.exe"
    )
).resolve()
sys.path.insert(0, str(stage / "scripts"))
from ui_fixture import start, seed_projection


def close_test_instance(directory):
    import psutil

    directory = Path(directory).resolve()
    if directory.parent != test_root or not directory.name.startswith("ui-native-"):
        raise ValueError("Unexpected test profile")
    target = str((directory / "profile").resolve()).casefold()
    try:
        processes = list(psutil.process_iter(["pid", "name"]))
    except (PermissionError, psutil.AccessDenied):
        return
    for process in processes:
        if (process.info["name"] or "").lower() not in {"zotero.exe", "zotero"}:
            continue
        try:
            args = process.cmdline()
            if Path(process.exe()).resolve() == zotero and any(
                a.lower() in ("-profile", "--profile")
                and i + 1 < len(args)
                and str(Path(args[i + 1]).resolve()).casefold() == target
                for i, a in enumerate(args)
            ):
                process.terminate()
                process.wait(10)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def run():
    sys.stdout.reconfigure(encoding="utf-8")
    subprocess.run(
        [sys.executable, str(stage / "scripts/build.py"), "--plugin-only"], check=True
    )
    test_root.mkdir(exist_ok=True, parents=True)
    last = test_root / "ui-last-run.txt"
    if last.exists():
        close_test_instance(last.read_text("utf-8"))
    run_dir = test_root / ("ui-native-" + uuid.uuid4().hex)
    profile = run_dir / "profile"
    extensions = profile / "extensions"
    extensions.mkdir(parents=True)
    library = run_dir / "library"
    library.mkdir()
    backend = run_dir / "fixture-data"
    backend.mkdir()
    seed_projection(backend / "profiles/chat-ui-test")
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    # Citation fixtures reference physical pages 2 and 3; include those pages
    # so native navigation can be checked against the reader's actual page.
    for physical_page in range(1, 4):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            (
                "BT /F1 18 Tf 70 690 Td (Synthetic research evidence. Physical page "
                + str(physical_page)
                + ".) Tj ET"
            ).encode("ascii")
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(run_dir / "source.pdf")
    from PIL import Image, ImageDraw, ImageFont

    scan = Image.new("RGB", (960, 480), "white")
    fontpath = (
        "/System/Library/Fonts/STHeiti Medium.ttc"
        if sys.platform == "darwin"
        else "C:/Windows/Fonts/msyh.ttc"
    )
    ImageDraw.Draw(scan).text(
        (130, 170),
        "扫描截图测试 256",
        font=ImageFont.truetype(fontpath, 62),
        fill="black",
    )
    scan.save(run_dir / "scan.pdf", resolution=120)
    version = json.loads((stage / "plugin/manifest.json").read_text("utf-8"))["version"]
    xpi = stage / "dist" / f"zotero-research-agent-{version}.xpi"
    if os.environ.get("ZRA_LIFECYCLE_PACKAGE"):
        xpi = Path(os.environ["ZRA_LIFECYCLE_PACKAGE"])
    initial = Path(os.environ.get("ZRA_LIFECYCLE_BASELINE") or xpi)
    shutil.copy2(initial, extensions / "research-agent@zra.local.xpi")
    if os.environ.get("ZRA_SOURCE_UPGRADE_PACKAGE"):
        shutil.copy2(
            os.environ["ZRA_SOURCE_UPGRADE_PACKAGE"], run_dir / "source-upgrade.xpi"
        )
    if os.environ.get("ZRA_LIFECYCLE_UI_ONLY") == "1":
        with zipfile.ZipFile(xpi) as package:
            for i in range(1, 4):
                if i == 1 and os.environ.get("ZRA_LIFECYCLE_BASELINE"):
                    shutil.copy2(xpi, run_dir / "upgrade-1.xpi")
                    continue
                with zipfile.ZipFile(
                    run_dir / f"upgrade-{i}.xpi", "w", zipfile.ZIP_DEFLATED
                ) as upgrade:
                    for name in package.namelist():
                        content = package.read(name)
                        if name == "manifest.json":
                            metadata = json.loads(content)
                            metadata["version"] = version + "." + str(i)
                            content = json.dumps(metadata).encode()
                        upgrade.writestr(name, content)
    manifest = {
        "manifest_version": 2,
        "name": "Isolated UI acceptance",
        "version": "0.1",
        "applications": {
            "zotero": {
                "id": "ui-check@local.invalid",
                "update_url": "https://updates.zra.invalid/test",
                "strict_min_version": "10.0",
                "strict_max_version": "10.0.*",
            }
        },
    }
    with zipfile.ZipFile(
        extensions / "ui-check@local.invalid.xpi", "w", zipfile.ZIP_DEFLATED
    ) as z:
        script = (
            "update_channel_ui_checks.js"
            if os.environ.get("ZRA_UPDATE_UI_ONLY") == "1"
            else "context_usage_ui_checks.js"
            if os.environ.get("ZRA_CONTEXT_USAGE_UI_ONLY") == "1"
            else "task_finish_ui_checks.js"
            if os.environ.get("ZRA_TASK_FINISH_UI_ONLY") == "1"
            else "processing_ui_checks.js"
            if os.environ.get("ZRA_PROCESSING_UI_ONLY") == "1"
            else "i18n_ui_checks.js"
            if os.environ.get("ZRA_I18N_UI_ONLY") == "1"
            else "source_upgrade_ui_checks.js"
            if os.environ.get("ZRA_SOURCE_UPGRADE_UI_ONLY") == "1"
            else "source_layout_ui_checks.js"
            if os.environ.get("ZRA_SOURCE_LAYOUT_UI_ONLY") == "1"
            else "plugin_lifecycle_ui_checks.js"
            if os.environ.get("ZRA_LIFECYCLE_UI_ONLY") == "1"
            else "settings_layout_ui_checks.js"
            if os.environ.get("ZRA_SETTINGS_LAYOUT_UI_ONLY") == "1"
            else "usage_citation_ui_checks.js"
            if os.environ.get("ZRA_USAGE_CITATION_UI_ONLY") == "1"
            else "client_interaction_ui_checks.js"
            if os.environ.get("ZRA_CLIENT_INTERACTION_UI_ONLY") == "1"
            else "model_search_ui_checks.js"
            if os.environ.get("ZRA_MODEL_SEARCH_UI_ONLY") == "1"
            else "capacity_ui_checks.js"
            if os.environ.get("ZRA_CAPACITY_UI_ONLY") == "1"
            else "model_menu_ui_checks.js"
            if os.environ.get("ZRA_MODEL_MENU_UI_ONLY") == "1"
            else "recovery_ui_checks.js"
            if os.environ.get("ZRA_RECOVERY_UI_ONLY") == "1"
            else "paper_picker_ui_checks.js"
            if os.environ.get("ZRA_PAPER_PICKER_UI_ONLY") == "1"
            else "sync_ui_checks.js"
            if os.environ.get("ZRA_SYNC_UI_ONLY") == "1"
            else "browser_ui_checks.js"
            if os.environ.get("ZRA_BROWSER_UI_ONLY") == "1"
            else "composer_ui_checks.js"
            if os.environ.get("ZRA_COMPOSER_UI_ONLY") == "1"
            else "navigation_ui_checks.js"
            if os.environ.get("ZRA_NAVIGATION_UI_ONLY") == "1"
            else "cache_ui_checks.js"
            if os.environ.get("ZRA_CACHE_UI_ONLY") == "1"
            else "chat_controls_ui_checks.js"
            if os.environ.get("ZRA_CHAT_CONTROLS_UI_ONLY") == "1"
            else "review_ui_checks.js"
            if os.environ.get("ZRA_REVIEW_UI_ONLY") == "1"
            else "tinyfish_ui_checks.js"
            if os.environ.get("ZRA_TINYFISH_UI_ONLY") == "1"
            else "native_ui_checks.js"
        )
        z.writestr("manifest.json", json.dumps(manifest))
        z.write(stage / "scripts" / script, "bootstrap.js")
    prefs = {
        "extensions.zotero.useDataDir": True,
        "extensions.zotero.dataDir": str(library),
        "extensions.zotero.firstRun": False,
        "browser.dom.window.dump.enabled": True,
        "extensions.logging.enabled": True,
        "extensions.zotero.debug.log": os.environ.get("ZRA_UI_DEBUG") == "1",
        "extensions.zotero.debug.level": 5,
        "extensions.zotero.firstRun2": False,
        "extensions.zotero.sync.autoSync": False,
        "extensions.autoDisableScopes": 0,
        "extensions.enabledScopes": 15,
        "extensions.update.enabled": False,
        "extensions.zra.namespace": "chat-ui-test",
        # A disposable test profile must never install into the user's Word
        # STARTUP folder or wait for Word to close.
        "extensions.zoteroWinWordIntegration.skipInstallation": True,
        "extensions.zoteroMacWordIntegration.skipInstallation": True,
        "extensions.zra.launchConsent": False,
        "extensions.zra.uiLanguage": os.environ.get("ZRA_UI_LANGUAGE", "auto"),
        "intl.locale.requested": "zh-CN",
        "app.update.auto": False,
    }
    if os.environ.get("ZRA_UPDATE_UI_ONLY") == "1":
        prefs["extensions.checkUpdateSecurity"] = (
            False  # This disposable loopback fixture only.
        )
    (profile / "user.js").write_text(
        "\n".join(
            "user_pref(" + json.dumps(k) + "," + json.dumps(v) + ");"
            for k, v in prefs.items()
        ),
        "utf-8",
    )
    fixture = start()
    if os.environ.get("ZRA_RECOVERY_UI_ONLY") == "1":
        from zotero_research.stages import StageRegistry

        recovery = backend / "lifecycle"
        recovery.mkdir()
        fixture.fixture.lifecycle_registry = StageRegistry(recovery)
        fixture.fixture.lifecycle_registry.pause("vector", True)
    port = fixture.server_port
    if os.environ.get("ZRA_UPDATE_UI_ONLY") == "1":
        from assemble_release import update_manifest

        target_versions = json.loads((stage / "versions.json").read_text("utf8"))
        feed = update_manifest(xpi, target_versions)
        feed["addons"]["research-agent@zra.local"]["updates"][0]["update_link"] = (
            f"http://127.0.0.1:{port}/fixture/update.xpi"
        )
        fixture.fixture.update_feed = feed
        fixture.fixture.update_xpi = xpi.read_bytes()
        with (
            zipfile.ZipFile(xpi) as package,
            zipfile.ZipFile(
                extensions / "research-agent@zra.local.xpi", "w", zipfile.ZIP_DEFLATED
            ) as bridge,
        ):
            for name in package.namelist():
                content = package.read(name)
                if name == "manifest.json":
                    metadata = json.loads(content)
                    metadata["version"] = "0.3.46"
                    metadata["applications"]["zotero"]["update_url"] = (
                        f"http://127.0.0.1:{port}/fixture/updates.json"
                    )
                    content = json.dumps(metadata).encode()
                bridge.writestr(name, content)
    (backend / "endpoint.json").write_text(
        json.dumps({"service": "zotero-research-agent", "protocol": 1, "port": port}),
        "utf-8",
    )
    (backend / "pairing.json").write_text(
        json.dumps({"protocol": 1, "token": "ui-test"}), "utf-8"
    )
    env = dict(
        os.environ,
        ZRA_HOME=str(backend),
        ZRA_UI_TEST_DIR=str(run_dir),
        ZRA_UI_FIXTURE=f"http://127.0.0.1:{port}",
        ZRA_UPDATE_TARGET_VERSION=version,
    )
    shape = os.environ.get("ZRA_INTERACTION_SHAPE")
    if shape:
        shutil.copyfile(shape, run_dir / "shape.json")
        with zipfile.ZipFile(
            extensions / "ui-check@local.invalid.xpi", "w", zipfile.ZIP_DEFLATED
        ) as z:
            z.writestr("manifest.json", json.dumps(manifest))
            z.write(stage / "scripts/interaction_bench.js", "bootstrap.js")
    startup = None
    if sys.platform == "win32":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
    proc = None
    print("isolated profile", run_dir, flush=True)
    last.write_text(str(run_dir), "utf-8")
    try:
        with (run_dir / "zotero.log").open("wb") as log:
            proc = subprocess.Popen(
                [str(zotero), "-no-remote", "-profile", str(profile)],
                env=env,
                startupinfo=startup,
                stdout=log,
                stderr=log,
            )
            killed = False
            for _ in range(210):
                if (
                    os.environ.get("ZRA_RECOVERY_UI_ONLY") == "1"
                    and not killed
                    and (run_dir / "kill-ready.json").exists()
                ):
                    r = fixture.fixture.lifecycle_registry
                    assert r.lifecycle_status()["connected"]
                    userjs = profile / "user.js"
                    userjs.write_text(
                        "\n".join(
                            line
                            for line in userjs.read_text().splitlines()
                            if "extensions.zra.launchConsent" not in line
                        )
                    )
                    proc.kill()
                    proc.wait(10)
                    killed = True
                    time.sleep(31)
                    assert r.lifecycle_status()["auto_paused"]
                    assert r.controls()["vector_paused"]
                    print(
                        "Zotero SIGKILL: heartbeat expired; manual pause retained",
                        flush=True,
                    )
                    proc = subprocess.Popen(
                        [str(zotero), "-no-remote", "-profile", str(profile)],
                        env=env,
                        stdout=log,
                        stderr=log,
                    )
                if (run_dir / "report.json").is_file():
                    break
                if proc.poll() not in (None, 0):
                    raise RuntimeError(f"Isolated Zotero exited {proc.returncode}")
                time.sleep(1)
            report = json.loads((run_dir / "report.json").read_text("utf-8"))
            print(
                "phase",
                report["phase"],
                "checked",
                len(report["checks"]),
                "error",
                report.get("error"),
                flush=True,
            )
            print(
                json.dumps(
                    {k: report.get(k) for k in ("sidebar", "expanded")},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            assert report["phase"] == "passed", report.get("error")
            if os.environ.get("ZRA_RECOVERY_UI_ONLY") == "1":
                r = fixture.fixture.lifecycle_registry
                assert (
                    killed
                    and r.lifecycle_status()["connected"]
                    and r.controls()["vector_paused"]
                )
                print(
                    "Real Zotero restart resumed lifecycle automatically; manual pause retained",
                    flush=True,
                )
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        close_test_instance(run_dir)
        fixture.shutdown()
        fixture.server_close()


if __name__ == "__main__":
    run()
