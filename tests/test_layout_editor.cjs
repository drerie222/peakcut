/* Verify the rendered layout selector and remake request in the real editor. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium, devices } = require("playwright");

const site = "https://peakcut.example.test";
const html = fs.readFileSync("web/index.html", "utf8");
const layouts = {
  full_gameplay: "Full Gameplay / TikTok",
  blur: "Full frame + blurred fill",
  zoom: "Zoomed in + blurred fill",
  crop: "Fill the screen (centre crop)",
  gameplay: "Gameplay + facecam (blurred fill)",
};
const clip = { id:"clip01", title:"The last corner", hook:"THE LAST CORNER", description:"",
  start:0, end:9, score:92, version:1, status:"done", layout:"gameplay", style:"clean", file:"clip.mp4", cover:"clip.jpg",
  speech_source:"mixed", audio_source:"programme" };
const job = { id:"synthetic-job", kind:"video", status:"done", title:"Synthetic race", created:1,
  duration:9, source:{ name:"Synthetic race", type:"file" }, clips:[clip], options:{layout:"gameplay"} };

(async () => {
  const browser = await chromium.launch({ executablePath:process.env.CHROMIUM_PATH || undefined, args:["--no-sandbox"] });
  try {
    const page = await browser.newPage({ ...devices["iPhone 13"] });
    let update, rating;
    let version = 1;
    await page.route("**/*", async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== site) return route.abort();
      if (url.pathname.startsWith("/app/")) return route.fulfill({body:html, contentType:"text/html"});
      if (url.pathname === "/api/status") return route.fulfill({json:{user:{name:"Fixture"}, links:{}, draft_only:true,
        styles:{clean:"Clean"}, layouts, ai:{ready:true}}});
      if (url.pathname === "/api/sync") {
        const same = url.searchParams.get("v") === String(version);
        // After a remake the page asks again. Answer with no list, so that refresh cannot
        // wipe the watchlist the test builds next.
        if (same || version > 1) return route.fulfill({json:{v:version}});
        return route.fulfill({json:{v:version, creators:[], jobs:[job], accounts:[], unread:0}});
      }
      if (url.pathname === "/api/jobs/synthetic-job/clips/clip01/render" && req.method() === "POST") {
        update = req.postDataJSON();
        clip.layout = update.layout;
        clip.status = "queued";
        version += 1;
        return route.fulfill({json:job});
      }
      if (url.pathname === "/api/jobs/synthetic-job/clips/clip01/rating" && req.method() === "PUT") {
        rating = req.postDataJSON();
        const saved = {rating:rating.rating, reasons:rating.reasons};
        clip.ratings = {[rating.version]:saved};
        version += 1;
        return route.fulfill({json:saved});
      }
      return route.fulfill({json:{}});
    });
    await page.goto(site + "/app/videos");
    await page.getByRole("button", {name:"Open clip: The last corner"}).click();
    await page.getByText("Bad clip", {exact:true}).click();
    await page.getByLabel("Missing context").check();
    const rated = page.waitForResponse(r => r.url().endsWith("/clips/clip01/rating"));
    await page.getByRole("button", {name:"Save bad rating"}).click();
    await rated;
    assert.deepEqual(rating, {version:1, rating:"bad", reasons:["no_context"]});
    await page.getByText("The clip keeps the original live audio.").waitFor();
    await page.getByText("those voices cannot be told apart").waitFor();
    const picker = page.getByRole("combobox", {name:"Layout"});
    assert.equal(await picker.inputValue(), "gameplay");
    assert.deepEqual(await picker.locator("option").allTextContents(), Object.values(layouts));
    await picker.selectOption({label:"Full Gameplay / TikTok"});
    const saved = page.waitForResponse(r => r.url().endsWith("/clips/clip01/render"));
    await page.getByRole("button", {name:"Save and re-make clip"}).click();
    await saved;
    assert.equal(update.layout, "full_gameplay");
    console.log("The mobile clip editor saves versioned feedback and keeps both new and legacy remake layouts.");

    const liveText = await page.evaluate(() => {
      const card = {
        id: "live1", title: "Quiet GTA", uploader: "Synthetic", stage: "Recording",
        source: {name: "Quiet GTA"}, clips: [],
        live: {elapsed: 400, lines: [], level: [-42], chat: null, checks: 1, buffer_sec: 120, pending_clips: 0,
               every_min: 3, verdicts: [{t: 90, result: "Quiet stretch queued for a visual review"}],
               quiet: {used: 2, per_hour: 6, interval: 600}}
      };
      const holder = document.createElement("div");
      holder.innerHTML = liveHtml(card);
      const withBudget = holder.innerText;
      card.live.quiet = null;
      holder.innerHTML = liveHtml(card);
      return {withBudget, without: holder.innerText};
    });
    assert.match(liveText.withBudget, /2\/6/);
    assert.match(liveText.withBudget, /Quiet reviews this hour/);
    assert.doesNotMatch(liveText.without, /Quiet reviews this hour/);

    await page.evaluate(() => {
      S.creators = [{id: "c1", name: "Racer", auto_watch: true, watchlist: {order: 1, priority: "A"},
                     channels: {twitch: "https://twitch.tv/racer"}, live_job: "job1"}];
      S.jobs = [{id: "job1", creator: "c1", watch_broadcast: "b", status: "live", duration: 400, title: "Quiet GTA",
                 clips: [], stage: "Recording",
                 candidates: [{id: "m1", start: 12, end: 87, state: "rejected", signal: "Quiet review",
                               analysis: "skipped_static", reason: "AI not called: the picture barely changed."}],
                 pipeline: {visual_checks: 1, quiet_reviews: 2, quiet_skipped_static: 3, quiet_skipped_budget: 1}}];
      S.status = {user: {name: "Fixture", email: "fixture@example.test"}, accounts: [], watchlist: {limit: 1, ceiling: 1}};
      go("watchlist");
    });
    const watch = await page.locator("#watch-rows").innerText();
    assert.match(watch, /2 quiet reviews/);
    assert.match(watch, /3 still pictures skipped/);
    assert.match(watch, /1 skipped at the quiet-review limit/);
    await page.getByText("0 waiting · 0 accepted · 1 rejected").click();
    const open = await page.locator("#watch-rows").innerText();
    assert.match(open, /still picture/);
    assert.match(open, /the picture barely changed/);
    console.log("The live card and watchlist show the quiet-review budget without offering a post.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
