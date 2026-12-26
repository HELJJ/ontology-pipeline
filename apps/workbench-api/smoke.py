"""Local smoke against the paired samples. Requires Playwright and Chrome."""

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import Popen
from threading import Thread
from time import sleep
from urllib.request import urlopen

import uvicorn
from playwright.sync_api import sync_playwright


def start(stack, args, cwd, url):
    proc = Popen(args, cwd=cwd)
    stack.callback(proc.wait)
    stack.callback(proc.terminate)
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("服务启动失败")
        try:
            with urlopen(url, timeout=1):
                return
        except OSError:
            sleep(0.2)
    raise TimeoutError(url)


def conflict(page):
    other = page.context.new_page()
    other.goto(page.url)
    other.get_by_role("button", name="解析块").click()
    for tab, note in ((page, "甲"), (other, "乙")):
        tab.locator(".entry").nth(4).click()
        field = tab.locator(".detail textarea")
        field.fill(field.input_value() + note)
        tab.get_by_text("修订与审核", exact=True).click()
        tab.get_by_placeholder("填写姓名").fill("浏览器回归")
        tab.get_by_placeholder("填写修订、审核或重算理由").fill("并发修订")
    page.get_by_text("保存草稿", exact=False).click()
    page.get_by_text("修订已保存").wait_for()
    other.get_by_text("保存草稿", exact=False).click()
    other.get_by_text("版本冲突", exact=False).wait_for()
    other.get_by_text("重新读取", exact=True).click()
    other.get_by_text("当前值 v1", exact=False).wait_for()
    assert other.locator(".after").inner_text().endswith("乙")
    assert "未保存" in other.locator(".summary").inner_text()
    other.get_by_text("以草稿覆盖", exact=False).click()
    other.get_by_text("保存草稿", exact=False).click()
    other.get_by_text("修订已保存").wait_for()
    other.close()
    page.reload()
    page.get_by_role("button", name="解析块").click()
    page.locator(".entry").nth(4).click()
    assert page.locator(".detail textarea").input_value().endswith("乙")


with ExitStack() as stack:
    directory = stack.enter_context(TemporaryDirectory())
    os.environ["WB_DB"] = str(Path(directory) / "smoke.sqlite3")
    url = "http://127.0.0.1:5178"
    server = uvicorn.Server(uvicorn.Config("main:app", port=8030, log_level="error"))
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    stack.callback(thread.join, 5)
    stack.callback(setattr, server, "should_exit", True)
    for _ in range(100):
        if server.started:
            break
        sleep(0.1)
    assert server.started
    start(
        stack,
        ["node", "node_modules/vite/bin/vite.js", "--port", "5178", "--strictPort"],
        "../workbench-web",
        url,
    )
    with sync_playwright() as pw:
        executable = os.environ.get("WB_BROWSER_EXE")
        browser = (
            pw.chromium.launch(executable_path=executable)
            if executable
            else pw.chromium.launch(channel="chrome")
        )
        page = browser.new_context().new_page()
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.get_by_role("link", name="进入审核").nth(5).wait_for()
        page.get_by_role("link", name="进入审核").first.click()
        page.wait_for_function("()=>document.querySelector('canvas')?.width>500")
        page.wait_for_function(
            "()=>document.querySelector('canvas').toDataURL().length>100000"
        )
        page.get_by_label("缩小").click()
        page.get_by_label("缩小").click()
        page.get_by_text("50%", exact=True).wait_for()
        page.wait_for_function(
            """() => {
                const canvas = document.querySelector('.sheet canvas');
                if (!canvas || !canvas.offsetWidth || canvas.offsetWidth > 0.6 * document.querySelector('.frame').clientWidth) return false;
                const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
                return pixels.some((v,i) => i % 4 === 0 && v < 140 && pixels[i+3] > 0);
            }"""
        )
        assert not page.locator(".pdf-error").count(), "PDF.js 未完成原生渲染"
        page.get_by_title("恢复适宽").click()
        page.locator(".paper [data-block]").first.click()
        page.locator(".sheet .chosen").wait_for()
        page.get_by_role("button", name="解析块").click()
        page.locator(".entry").nth(4).click()
        page.locator(".sheet .chosen").wait_for()
        page.locator(".sheet button").first.click()
        page.locator(".entry").first.evaluate("(b)=>b.scrollIntoView()")
        assert "chosen" in page.locator(".entry").first.get_attribute("class")
        if os.getenv("VITE_WB_WRITABLE") == "1":
            conflict(page)
        page.locator(".btn-next").click()
        page.get_by_text("PDF 原文 · 第 2 页").wait_for()
        page.get_by_text("返回队列", exact=False).click()
        for name in ("RAG 检索", "本体构建"):
            page.get_by_text(name).click()
            page.get_by_text("功能规划中").wait_for()
        assert not errors, errors
        browser.close()
        print("Smoke OK")
