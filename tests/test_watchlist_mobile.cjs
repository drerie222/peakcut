/* Responsive geometry in a real browser with a long, local-only watchlist fixture. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium, webkit, devices } = require("playwright");

const engine = process.env.PEAKCUT_BROWSER === "webkit" ? webkit : chromium;
const site = "https://peakcut.example.test";
const html = fs.readFileSync(process.env.PEAKCUT_TEST_HTML || "web/index.html", "utf8");
const screenshotDir = process.env.PEAKCUT_SCREENSHOTS;
const creator = {id:"mobile-fixture", name:"Beispielstreamer mit einem längeren Namen", channel:"https://www.twitch.tv/fixture",
  channels:{twitch:"https://www.twitch.tv/fixture"}, accounts:[], watchlist:{order:1, priority:"B"}, auto_watch:false,
  watch_status:{platform:"Twitch", state:"offline"}};
const clip = {id:"sample-clip", title:"A synthetic highlight", hook:"THE FINISH", description:"",
  version:1, status:"done", score:89, start:0, end:20, layout:"full_gameplay", style:"clean", file:"clip.mp4"};
const job = {id:"mobile-recording", kind:"live", watch_broadcast:"fixture", status:"done", created:1, title:"Beispiel",
  stage:"Recording ended", creator:creator.id, source:{name:"Beispiel", type:"live"}, duration:684, clips:[clip],
  recording_quality:{width:1920,height:1080,fps:60,audio_codec:"aac",audio_hz:48000,bitrate:7200000},
  error:"Die Aufnahme konnte nach einer kurzen Unterbrechung nicht wieder verbunden werden.",
  candidates:[{id:"first", start:0, end:75, signal:"Scheduled review", state:"rejected",
    reason:"Eine ungewöhnlich lange Diagnose mit Unicode: Übertragungsunterbrechung".repeat(4)}]};
clip.watch_export = {state:"draft"};

async function serve(page, extraStatus) {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname.startsWith("/app/")) return route.fulfill({body:html, contentType:"text/html"});
    if (url.pathname === "/api/status") return route.fulfill({json:{user:{name:"Fixture"}, links:{},
      ai:{ready:true}, draft_only:true, styles:{clean:"Clean"}, layouts:{full_gameplay:"Full Gameplay / TikTok"},
      ...(extraStatus || {})}});
    if (url.pathname === "/api/sync") return route.fulfill({json:{v:1, creators:[creator], jobs:[job], accounts:[]}});
    return route.fulfill({json:{}});
  });
}

(async () => {
  const browser = await engine.launch(engine === chromium && process.env.CHROMIUM_PATH
    ? {executablePath:process.env.CHROMIUM_PATH, args:["--no-sandbox"]} : {});
  try {
    for (const width of [320, 375, 390, 430, 640, 1000]) {
      const {defaultBrowserType, ...iphone} = devices["iPhone 13"];
      const page = await browser.newPage({...iphone, viewport:{width, height:844}});
      await serve(page);
      await page.goto(site + "/app/watchlist");
      const name = page.getByRole("button", {name:creator.name, exact:true});
      await name.waitFor();
      const stream = page.locator('#watch-rows [data-l="Stream"]');
      const highlights = page.locator('#watch-rows [data-l="Highlights and clips"]');
      const wrap = async locator => locator.evaluate(el => ({width:el.clientWidth, height:el.clientHeight,
        overflow:el.scrollWidth - el.clientWidth}));
      const size = await wrap(stream);
      if (screenshotDir && width === 390) {
        fs.mkdirSync(screenshotDir, {recursive:true});
        await page.screenshot({path:path.join(screenshotDir, `watchlist-${engine.name()}-390.jpg`), quality:80});
      }
      if (process.env.PEAKCUT_BASELINE_CASE) {
        if (width === 390) console.log(engine.name(), width, size);
        await page.close();
        continue;
      }
      assert.match(await stream.innerText(), /Disabled/);
      assert.match(await highlights.innerText(), /1 finished highlight/);
      assert.match(await highlights.innerText(), /1 Buffer draft/);
      assert.match(await highlights.innerText(), /could not|konnte/i);
      assert.ok(size.width >= (width <= 640 ? width * 0.72 : 145), `stream width ${size.width} at ${width}`);
      if (width <= 640) assert.ok(size.height < 155, `stream height ${size.height} at ${width}`);
      for (const button of ["Enable", "Edit"]) {
        const area = await page.getByRole("button", {name:`${button} ${creator.name}`}).boundingBox();
        assert.ok(area.x >= 0 && area.x + area.width <= width + 1);
        if (width <= 640) assert.ok(area.height >= 44 && area.width >= 44, `touch area for ${button}`);
      }
      await highlights.locator("summary").first().click();
      assert.ok((await wrap(highlights)).overflow <= 1, `expanded diagnostics overflow at ${width}`);
      if (width === 390) {
        for (const route of ["videos", "creators/mobile-fixture", "settings", "usage"]) {
          await page.goto(site + "/app/" + route);
          await page.locator("#main").waitFor();
          assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), route);
        }
        await page.goto(site + "/app/videos");
        await page.getByRole("button", {name:"Open clip: A synthetic highlight"}).click();
        const editor = await page.locator("#clipdlg").boundingBox();
        assert.ok(editor.x >= 0 && editor.x + editor.width <= width + 1, "clip editor fits");
      }
      await page.close();
    }
    const notePage = await browser.newPage({viewport:{width:390, height:844}});
    await serve(notePage, {vod:{pending:2, reason:"recording",
      line:"2 new videos waiting. Every recording slot is in use, so clipping waits. Live comes first. Left out: Alpha ancient (it is older than the 72 hour limit)."}});
    await notePage.goto(site + "/app/watchlist");
    const note = notePage.locator("#vod-queue");
    await note.waitFor();
    const noteText = await note.innerText();
    assert.match(noteText, /2 new videos waiting/);
    assert.match(noteText, /Left out: Alpha ancient/);
    assert.doesNotMatch(noteText, /<|script/i);
    await notePage.close();
    console.log(`${engine.name()}: watchlist geometry, touch controls and mobile views checked`);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
