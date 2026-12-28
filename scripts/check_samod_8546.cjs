// Read-only Chrome regression against a locally deployed single-document preview.
const { chromium } = require("playwright-core");
const payload = require("../runs/evidence_pipeline/samod_batch1/workbench_8546/workbench_8546_payload.json");
const assert = require("node:assert/strict");
const port = 8546,
  origin = "http://127.0.0.1:" + port,
  doc = payload.build.request.documents[0].document_sha256;
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const c = await browser.newContext({
      viewport: { width: 1500, height: 960 },
    });
    const errors = [];
    await c.route("**/*", (r) => {
      const u = new URL(r.request().url());
      if (u.origin !== origin || r.request().method() !== "GET") {
        console.log("blocked", u.pathname);
        return r.abort();
      }
      return r.continue();
    });
    c.on("page", (p) =>
      p.on("pageerror", (e) => {
        errors.push(e.message);
        console.log(e.message);
      }),
    );
    const p = await c.newPage();
    p.setDefaultTimeout(5000);
    await p.goto(origin + "/ontology?doc=" + doc);
    const body = () => p.locator("body").innerText();
    await p.waitForTimeout(1250);
    const tab = (name) => p.getByRole("tab", { name, exact: true }).click();
    const shot = async (name) =>
      p.screenshot({ path: port + "-" + name + ".png" });
    await p.locator(".answer").first().waitFor();
    assert(
      (await body()).includes("5 / 5 查询命中") &&
        (await body()).includes("实际查询 5 条"),
    );
    const report = payload.report;
    assert.deepEqual(
      await p.locator(".answer").allInnerTexts(),
      report.reports.queries.map((q) => q.answer),
    );
    await p.locator(".answer").first().scrollIntoViewIfNeeded();
    await shot("cq");
    await p.getByText("逐题查询、答案与原文证据").click();
    for (let i = 0; i < 5; i++) {
      const q = report.reports.queries[i],
        row = p.locator("details details").nth(i);
      const summary = row.locator("summary");
      assert((await summary.innerText()).includes([1, 2, 2, 1, 3][i] + " 行"));
      await summary.click();
      assert.deepEqual(JSON.parse(await row.locator("pre").innerText()), [
        q.query,
        q.answers,
        q.sparql_rows,
      ]);
      await row.getByRole("button").click();
      const a = p.locator(".source a").first(),
        href = await a.getAttribute("href");
      console.log(q.answers[0][0], href);
      const source = report.materials.find(
        (m) => m.unit_id === report.outputs[1].items[i].evidence[0].unit_id,
      ).unit.sources[0];
      const params = new URL(href, origin).searchParams;
      assert.equal(params.get("page"), String(source.physical_page));
      assert.equal(params.get("block"), source.block);
      assert.equal(
        params.get("result"),
        payload.build.request.documents[0].result_sha256,
      );
      const [newp] = await Promise.all([c.waitForEvent("page"), a.click()]);
      try {
        await newp.locator(".sheet .chosen").waitFor({ timeout: 9000 });
        await newp.locator(".sheet canvas,.sheet img").first().waitFor();
        const [x, y, w, h] = await newp
          .locator(".sheet .chosen")
          .evaluate((el) =>
            ["left", "top", "width", "height"].map(
              (k) => parseFloat(el.style[k]) / 100,
            ),
          );
        const bbox = [x, y, x + w, y + h].map((n) => +n.toFixed(3));
        assert.deepEqual(bbox, source.evidence.bbox);
        console.log(bbox);
        await newp.screenshot({ path: port + "-" + i + ".png" });
      } catch (e) {
        console.log((await newp.locator("body").innerText()).slice(0, 500));
        throw e;
      }
      await newp.close();
      await p.keyboard.press("Escape");
      await p.locator(".el-drawer").waitFor({ state: "hidden" });
      await summary.click();
    }
    await p.getByText("逐题查询、答案与原文证据").click();
    for (const name of ["术语表", "概念树", "结构图", "实例图"]) {
      await tab(name);
      await p.waitForTimeout(250);
      console.log(name, await p.locator(".result,.card").count());
    }
    for (const [css, n] of [
      [".record", 35],
      [".attribute", 101],
      [".catalog>div", 35],
      [".catalog p", 171],
    ])
      assert.equal(await p.locator(css).count(), n, css);
    await p.locator(".graph").scrollIntoViewIfNeeded();
    await shot("graph");
    await p.locator(".record").nth(18).click();
    await p.locator(".inspector").waitFor();
    await shot("focus");
    await p.locator(".catalog>div").last().locator(".el-button").click();
    await p.locator(".catalog p button").last().click();
    await p.locator(".source a").first().waitFor();
    await p.keyboard.press("Escape");
    await tab("验证报告");
    console.log("validation", (await body()).slice(-300));
    await tab("导出下载");
    assert.equal(await p.locator(".result button:disabled").count(), 3);
    await p.locator(".result").last().scrollIntoViewIfNeeded();
    await shot("export");
    await tab("双放行检索");
    await p.locator("form input").last().fill("软管");
    await p.getByText("本地检索", { exact: true }).last().click();
    await p.locator(".entry").first().waitFor();
    console.log("hits", await p.locator(".entry").count());
    await p
      .locator("tr")
      .filter({ hasText: "炮孔钻机" })
      .locator(".peek")
      .click();
    await p.waitForTimeout(700);
    assert(!(await body()).includes("单文档试验版"));
    await tab("验证报告");
    console.log("original", (await body()).slice(-280));
    await p
      .locator("tr")
      .filter({ hasText: "二次衬砌施工质量控制指南" })
      .locator(".peek")
      .click();
    await p.getByText("逐题查询、答案与原文证据").waitFor();
    await p.setViewportSize({ width: 420, height: 860 });
    await tab("实例图");
    await p.waitForTimeout(400);
    console.log(
      "narrow",
      await p.locator(".record").count(),
      await p.locator(".attribute").count(),
    );
    assert.equal(await p.locator(".catalog p").count(), 171);
    await p.locator(".catalog h3").scrollIntoViewIfNeeded();
    await shot("narrow");
    assert.deepEqual(errors, []);
    for (const path of ["/library", "/tasks", "/rag?doc=" + doc]) {
      await p.goto(origin + path);
      await p.waitForTimeout(1100);
      const text = await body();
      console.log(path, text.slice(0, 110));
      assert(text.length > 70);
      if (path.startsWith("/rag")) assert(text.includes("单文档试验版"));
    }
    assert.deepEqual(errors, []);
    console.log("PASS");
  } finally {
    await browser.close();
  }
})();
