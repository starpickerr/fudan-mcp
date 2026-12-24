"""Check the frozen CLI, Windows file dependency, and bundled Chromium."""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright


def check_grade_pages(page):
    # Exercise the real DOM reader with the bundled browser, without a campus session.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from elearning_mcp.gradebook import read_page

    def respond(route):
        first = not route.request.url.endswith("?page=2")
        key = 1 if first else 2
        score = "0 / 100" if first else "讲师未发布此评分 / 100"
        link = '<div class="pagination"><a rel="next" href="?page=2">Next</a></div>' if first else ""
        route.fulfill(content_type="text/html;charset=utf-8", body=f"""
            <table id="grades_summary"><tr class="student_assignment assignment_graded" id="submission_{key}">
            <th class="title"><a>作业</a></th>
            <td class="assignment_score"><span hidden>99</span><span class="grade">{score}</span></td>
            </tr></table>{link}""")

    page.route("**/*", respond)
    book = read_page(page, "https://example.invalid", 42, lambda: None, include_totals=False)
    assert book["items"]["1"]["score"] == 0
    assert book["items"]["2"]["score"] is None and book["items"]["2"]["unposted"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    server = parser.parse_args().server
    binary = server / ("elearning-mcp.exe" if os.name == "nt" else "elearning-mcp")
    helper = server / ("course-ocr.exe" if os.name == "nt" else "course-ocr")
    assert helper.is_file() and os.access(helper, os.X_OK), "Missing native course image reader"
    if os.name == "nt":
        from PyInstaller.archive.readers import CArchiveReader

        assert (server / "_internal").is_dir(), "Windows must reuse the cached runtime rather than extracting it on every launch."
        modules = CArchiveReader(str(binary)).open_embedded_archive("PYZ.pyz").toc
        assert "win32timezone" in modules, "Frozen Windows downloads cannot read file metadata without win32timezone."
    clean_env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "TEMP", "TMP", "HOME"}}
    help_text = subprocess.check_output([str(binary), "--help"], env=clean_env, timeout=60).decode("utf-8")
    assert "由 DSH 提供凭据" in help_text, "Packaged CLI did not return UTF-8 help in a pipe."
    with tempfile.TemporaryDirectory() as folder:
        stopped = subprocess.run([str(binary), "--data-dir", folder], input=b"", env=clean_env,
                                 capture_output=True, timeout=60, check=True)
        assert b"Traceback" not in stopped.stderr, stopped.stderr
        invalid = Path(folder) / "课程 公告.png"
        invalid.write_bytes(b"invalid image")
        failed = subprocess.run([str(helper), str(invalid)], env=clean_env, capture_output=True, timeout=40)
        assert failed.returncode in (1, 2) and not failed.stdout, "Invalid images must fail without OCR text"
    cache = server / "browsers"
    if not cache.is_dir():
        raise RuntimeError("The plugin archive does not include the login browser.")
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(cache)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, chromium_sandbox=True,
                                             proxy={"server": "http://127.0.0.1:1"})
        try:
            page = browser.new_page(offline=True)
            page.goto("data:text/html,<title>Offline login check</title>")
            assert page.title() == "Offline login check"
            check_grade_pages(page)
            print(f"Packaged Chromium {browser.version} rendered the offline page.")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
