// npm install --prefix .build/tools playwright-core
const { chromium } = require("../.build/tools/node_modules/playwright-core");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");

(async () => {
  const server = spawn(process.env.PYTHON || "python", ["scripts/demo.py"], {env: {...process.env, PORT:"18080"}, stdio: ["ignore","ignore","pipe"]});
  let browser;
  try {
    await Promise.race([once(server.stderr, "data"), once(server, "exit").then(() => { throw Error("Startup failed"); })]);
    server.stderr.resume();
    browser = await chromium.launch({channel: "chrome", headless:true});
    const errors = [];
    const page = await browser.newPage();
    page.on("pageerror", e => errors.push(String(e)));
    for (const [width, height] of [[1440,1000],[390,844]]) {
      await page.setViewportSize({width,height});
      await page.goto("http://127.0.0.1:18080/");
      await page.getByText("Sample data").waitFor();
      await page.locator("#records tr").first().waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({path: ".build/dashboard-" + width + ".png",fullPage:true});
      await page.click("#live");
      await page.click('[data-window="15"]');
      await page.getByText("Per 30 sec").waitFor();
      await page.click("#probe");
      await page.getByText(/Passed in/).waitFor();
      await page.click("#more");
      assert.equal(await page.locator("#records tr").count(),30);
      await page.selectOption("#filter","error");
      assert.equal(await page.locator("#records .ok").count(),0);
    }
    assert.deepEqual(errors,[]);
    console.log("Desktop and mobile browser checks passed");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(e => { console.error(e); process.exitCode=1; });
