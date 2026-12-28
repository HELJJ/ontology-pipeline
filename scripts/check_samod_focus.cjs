const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const port = Number(process.argv[2] || 8546);
assert([20671, 8546].includes(port));
const origin = "http://127.0.0.1:" + port;
const doc = "cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d";
(async () => {
  const b = await chromium.launch({ channel: "chrome" });
  try {
    const p = await b.newPage();
    p.setDefaultTimeout(6000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    await p.route("**/*", (r) => {
      const u = new URL(r.request().url());
      if (u.origin !== origin || r.request().method() !== "GET")
        return r.abort();
      if (
        port === 20671 &&
        u.pathname.startsWith("/api/") &&
        !u.pathname.startsWith("/api/v1/ontology")
      ) {
        u.port = "8546";
        return r.continue({ url: u.href });
      }
      return r.continue();
    });
    const tab = (name) => p.getByRole("tab", { name, exact: true }).click();
    for (const width of [390, 1500, 320, 420]) {
      await p.setViewportSize({ width, height: 844 });
      await p.goto(origin + "/ontology?doc=" + doc);
      await p.locator(".answer").first().waitFor();
      await tab("实例图");
      for (const mode of [
        "directory",
        "switch-card",
        "fresh-card",
        "switch-directory",
        "last-directory",
      ]) {
        if (mode === "fresh-card") {
          await p.reload();
          await p.locator(".answer").first().waitFor();
          await tab("实例图");
        }
        if (mode.startsWith("switch")) {
          await p
            .locator("tr")
            .filter({ hasText: "炮孔钻机" })
            .locator(".peek")
            .click();
          await p.locator(".graph .record").first().waitFor();
          await p.waitForFunction(
            () => document.querySelectorAll(".record").length === 9,
          );
          await p
            .locator("tr")
            .filter({ hasText: "二次衬砌施工质量控制指南" })
            .locator(".peek")
            .click();
        }
        await p.locator(".catalog").waitFor();
        await p
          .locator(".graph")
          .evaluate((el) => el.scrollIntoView({ block: "start" }));
        await p.waitForTimeout(350);
        const i =
          mode === "last-directory"
            ? 34
            : mode.endsWith("directory")
              ? 0
              : width === 1500
                ? 18
                : 1;
        const target = p.locator(".card.entity").nth(i);
        const shot = (phase) =>
          p.screenshot({ path: [port, width, mode, phase].join("-") + ".png" });
        const measure = () =>
          target.evaluate((el) => {
            const card = el.getBoundingClientRect(),
              box = el.closest(".canvas").getBoundingClientRect();
            return {
              width: card.width,
              height: card.height,
              dx: card.x + card.width / 2 - box.x - box.width / 2,
              dy: card.y + card.height / 2 - box.y - box.height / 2,
              scroll: document.documentElement.scrollWidth,
              font: getComputedStyle(el.querySelector("b")).fontSize,
            };
          });
        const before = await measure();
        await shot("before");
        const name = await target.getAttribute("title");
        assert.equal(await p.locator(".record").count(), 35);
        assert.equal(await p.locator(".catalog p").count(), 171);
        assert.equal(
          await p.locator(".attribute").count(),
          width === 1500 ? 101 : 171,
        );
        if (mode.endsWith("directory"))
          await p.locator(".catalog .el-button").nth(i).click();
        else await target.click();
        await p.locator(".inspector").waitFor();
        await p.waitForTimeout(750);
        const after = await measure();
        await shot("after");
        console.log(width, mode, name, JSON.stringify({ before, after }));
        assert.equal(before.scroll, width);
        assert.equal(after.scroll, width);
        assert(after.width > before.width * 1.05 && after.width > 210);
        assert(Math.abs(after.dx) < 2 && Math.abs(after.dy) < 2);
        assert.equal(await p.locator(".inspector h3").innerText(), name);
        if (width !== 1500)
          assert((await target.locator(".attribute").count()) > 0);
        assert((await p.locator(".inspector .fact").count()) > 0);
        if (width === 320 && mode === "last-directory") {
          const end = await target.evaluate((el) => {
            el.scrollTop = el.scrollHeight;
            return (
              el.lastElementChild.lastElementChild.getBoundingClientRect()
                .bottom <= el.getBoundingClientRect().bottom
            );
          });
          assert(end);
          await shot("end");
        }
        await p.locator(".inspector .trace").click();
        await p.locator(".source a").first().waitFor();
        await p.keyboard.press("Escape");
        await p.locator(".el-drawer").waitFor({ state: "hidden" });
        await p.getByRole("button", { name: "返回全景" }).click();
        await p.waitForTimeout(300);
        assert.equal(await p.locator(".inspector").count(), 0);
        assert(Math.abs((await measure()).width - before.width) < 2);
      }
    }
    assert.deepEqual(errors, []);
    console.log("PASS");
  } finally {
    await b.close();
  }
})();
