"""Local smoke against the paired samples. Requires Playwright and Chrome."""

from contextlib import ExitStack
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


with ExitStack() as stack:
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
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.get_by_text("查看", exact=True).nth(5).wait_for()
        page.get_by_text("查看", exact=True).first.click()
        page.wait_for_function("()=>document.querySelector('canvas')?.width>500")
        page.wait_for_function(
            "()=>document.querySelector('canvas').toDataURL().length>100000"
        )
        page.locator(".entry").nth(4).click()
        page.locator(".sheet .chosen").wait_for()
        page.locator(".sheet button").first.click()
        page.locator(".entry").first.evaluate("(b)=>b.scrollIntoView()")
        assert "chosen" in page.locator(".entry").first.get_attribute("class")
        page.locator(".btn-next").click()
        page.get_by_text("PDF 原文 · 第 2 页").wait_for()
        page.get_by_text("返回队列", exact=False).click()
        for name in ("RAG 检索", "本体构建"):
            page.get_by_text(name).click()
            page.get_by_text("功能规划中").wait_for()
        assert not errors, errors
        browser.close()
        print("Smoke OK")
