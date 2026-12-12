/* The live card shows a chat fault without showing chat text. Local HTML, fixture API, no outside service. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const site = "https://peakcut.example.test";
const html = fs.readFileSync("web/index.html", "utf8");
const secret = "do not keep this sentence";
const creator = { id:"c1", name:"Fixture", channel:"https://www.youtube.com/@Fixture",
  channels:{ youtube:"https://www.youtube.com/@Fixture" }, profile:{}, auto_watch:false };
const job = { id:"job1", kind:"live", status:"live", title:"Night race", stage:"Recording", created:1,
  creator:"c1", uploader:"Fixture", source:{ name:"Night race", type:"url", url:"https://www.youtube.com/@Fixture" },
  clips:[], live:{ elapsed:30, buffer_sec:60, lines:[], level:[-40, -32], chat:[0, 1, 4, 2], checks:1,
    chat_fault:"youtube_timeout", jump:"Chat-Lachen", verdicts:[], every_min:3, pending_clips:0, words:0 } };

(async () => {
  const browser = await chromium.launch({ executablePath:process.env.CHROMIUM_PATH || undefined, args:["--no-sandbox"] });
  try {
    const page = await browser.newPage();
    let fault = "youtube_timeout";
    let version = 1;
    await page.route("**/*", async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== site) return route.abort();
      if (url.pathname.startsWith("/app/")) return route.fulfill({ body:html, contentType:"text/html" });
      if (url.pathname === "/api/status") return route.fulfill({ json:{
        user:{ name:"Fixture", email:"fixture@example.test", is_admin:true, role:"admin" },
        links:{}, draft_only:true, buffer_drafts:false, accounts:false, disk_tight:false, disk_full:false,
        styles:{ clean:"Clean" }, layouts:{ full_gameplay:"Full Gameplay / TikTok" },
        ai:{ ready:true, provider:"Fixture" }, waiting_count:0, waiting:[] } });
      if (url.pathname === "/api/sync") {
        if (url.searchParams.get("v") === String(version)) return route.fulfill({ json:{ v:version } });
        const live = { ...job.live, chat_fault:fault || null };
        return route.fulfill({ json:{ v:version, creators:[creator], jobs:[{ ...job, live }], accounts:[],
          unread:0, waiting_count:0, waiting:[] } });
      }
      if (url.pathname === "/api/notifications") return route.fulfill({ json:{ items:[] } });
      if (url.pathname === "/api/overview") return route.fulfill({ json:{ recording:1, creators:[], daily:[], paused:true, posts:[] } });
      if (req.method() !== "GET") return route.fulfill({ status:404, json:{ detail:"not this test" } });
      return route.fulfill({ json:{} });
    });
    await page.goto(site + "/app/creators/c1", { waitUntil:"domcontentloaded" });
    await page.locator("#live").getByText("Chat is paused (youtube_timeout)").waitFor();
    await page.locator("#live").getByText("Chat messages per second").waitFor();
    const card = await page.locator("#live").innerText();
    assert.match(card, /Loudness still counts/);
    assert.match(card, /Jump: Chat-Lachen/);
    assert.equal(card.includes(secret), false);
    assert.equal(await page.locator("#live .spark.chat i").count(), 4);
    fault = "";
    version += 1;
    await page.reload({ waitUntil:"domcontentloaded" });
    await page.locator("#live").getByText("Chat messages per second").waitFor();
    assert.equal(await page.locator("#live").getByText("Chat is paused").count(), 0);
    assert.match(await page.locator("#live").innerText(), /Jump: Chat-Lachen/);
    assert.equal((await page.locator("#live").innerText()).includes(secret), false);
    console.log("The live card names a chat fault and does not show message text.");
  } finally {
    await browser.close();
  }
})().catch(err => { console.error(err); process.exit(1); });
