/* The waiting list, against local HTML and a fixture API. No network service is contacted. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium, devices } = require("playwright");

const site = "https://peakcut.example.test";
const html = fs.readFileSync("web/index.html", "utf8");
const held = { id:"held1", title:"The bridge", hook:"THE BRIDGE", status:"held", start:0, end:12, score:40, version:1,
  file:"a.mp4", cover:"a.jpg", style:"clean", layout:"full_gameplay",
  error:"The end of the clip is black or unreadable.",
  quality:{issues:["The end of the clip is black or unreadable."]},
  entertainment:{score:42, band:"uncertain", rubric:{context:30}} };
const draft = { id:"draft1", title:"Buffer clip", status:"done", start:0, end:12, score:80, version:1,
  file:"b.mp4", cover:"b.jpg", watch_export:{state:"draft"}, buffer_remote_status:"draft" };
const broken = { id:"bad1", title:"Broken cut", status:"error", start:1, end:20, score:0, version:0,
  error:"The saved highlight could not be rendered." };
const job = { id:"job1", kind:"live", status:"done", title:"Night race", created:1, creator:"c1",
  source:{name:"Night race", type:"url"}, clips:[held, draft, broken] };
const rows = [
  { id:"disk", kind:"disk", title:"Disk space", reason:"Free space is near the reserve.", code:"disk_tight",
    job:"", clip:"", candidate:"", creator:"", open:"storage", retry:"", retry_at:0, at:5 },
  { id:"recording:job1", kind:"recording_fault", title:"Night race", reason:"The platform could not reconnect (capture: ffmpeg_exit).",
    code:"capture/ffmpeg_exit", job:"job1", clip:"", candidate:"", creator:"c1", open:"creator", retry:"", retry_at:0, at:4 },
  { id:"render:job1:bad1", kind:"render_failed", title:"Broken cut", reason:"The saved highlight could not be rendered.",
    code:"", job:"job1", clip:"bad1", candidate:"", creator:"c1", open:"clip", retry:"render", retry_at:0, at:3 },
  { id:"held:job1:held1", kind:"held_clip", title:"The bridge", reason:"The end of the clip is black or unreadable.",
    code:"", job:"job1", clip:"held1", candidate:"", creator:"c1", open:"clip", retry:"", retry_at:0, at:2 },
  { id:"buffer:job1:draft1", kind:"buffer_review", title:"Buffer clip", reason:"A Buffer draft is waiting for a person to review it.",
    code:"draft", job:"job1", clip:"draft1", candidate:"", creator:"c1", open:"clip", retry:"", retry_at:0, at:1 }
];

(async () => {
  const browser = await chromium.launch({ executablePath:process.env.CHROMIUM_PATH || undefined, args:["--no-sandbox"] });
  try {
    const page = await browser.newPage({ ...devices["iPhone 13"] });
    const posts = [];
    let version = 1;
    let waiting = rows.slice();
    await page.route("**/*", async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== site) return route.abort();
      posts.push(req.method() + " " + url.pathname);
      if (url.pathname.startsWith("/app/")) return route.fulfill({body:html, contentType:"text/html"});
      if (url.pathname === "/api/status") return route.fulfill({json:{
        user:{name:"Fixture", email:"fixture@example.test", is_admin:true, role:"admin"},
        links:{}, draft_only:true, buffer_drafts:false, accounts:false, disk_tight:true, disk_full:false,
        styles:{clean:"Clean"}, layouts:{full_gameplay:"Full Gameplay / TikTok"}, ai:{ready:true, provider:"Fixture"},
        waiting_count:waiting.length, waiting,
        setup:[{level:"error", code:"drafts", title:"Entwürfe", hint:"PEAKCUT_DRAFT_ONLY ist nicht 1. Setze es auf 1, damit nichts veröffentlicht wird."}]}});
      if (url.pathname === "/api/sync") {
        if (url.searchParams.get("v") === String(version)) return route.fulfill({json:{v:version}});
        return route.fulfill({json:{v:version, creators:[], jobs:[job], accounts:[], unread:0,
          waiting_count:waiting.length, waiting}});
      }
      if (url.pathname === "/api/overview") return route.fulfill({json:{recording:0, creators:[], daily:[], paused:true, posts:[]}});
      if (url.pathname === "/api/jobs/job1/clips/bad1/retry" && req.method() === "POST") {
        broken.status = "queued";
        waiting = waiting.filter(row => row.kind !== "render_failed");
        version += 1;
        return route.fulfill({json:job});
      }
      if (req.method() !== "GET") return route.fulfill({status:404, json:{detail:"not this test"}});
      return route.fulfill({json:{}});
    });
    await page.goto(site + "/app/waiting", {waitUntil:"domcontentloaded"});
    await page.locator("#title", {hasText:"Wartet auf dich"}).waitFor();
    const list = await page.locator("#waiting").innerText();
    assert.match(list, /The end of the clip is black or unreadable/);
    assert.match(list, /Fault code: capture\/ffmpeg_exit/);
    assert.match(list, /near the reserve/);
    assert.match(list, /Buffer draft is waiting/);
    assert.equal(await page.locator(".wait-row[data-kind=held_clip]").getByRole("button", {name:"Retry"}).count(), 0);
    assert.equal(await page.locator(".wait-row[data-kind=buffer_review]").getByRole("button", {name:"Retry"}).count(), 0);
    assert.equal(await page.locator(".wait-row[data-kind=recording_fault]").getByRole("button", {name:"Retry"}).count(), 0);
    await page.getByRole("button", {name:"Wartet auf dich"}).waitFor();
    assert.match(await page.locator("#nav").innerText(), /5/);
    assert.equal(await page.locator("#menuWait").innerText(), "5");
    const retry = page.getByRole("button", {name:"Retry render of Broken cut"});
    const box = await retry.boundingBox();
    assert.ok(box && box.height >= 44 && box.width >= 44, "retry stays a 44px target");
    const open = page.getByRole("button", {name:"Open clip: The bridge"});
    const openBox = await open.boundingBox();
    assert.ok(openBox && openBox.height >= 44 && openBox.width >= 44, "open stays a 44px target");
    assert.match(await page.locator(".wait-row[data-kind=setup]").innerText(), /PEAKCUT_DRAFT_ONLY ist nicht 1/);
    assert.equal(await page.locator(".wait-row[data-kind=setup]").getByRole("button", {name:"Retry"}).count(), 0);
    await page.evaluate(() => go("overview"));
    assert.match(await page.locator(".wait-banner", {hasText:"Die Einrichtung"}).innerText(), /1 Punkt/);
    await page.locator(".wait-banner", {hasText:"waiting on you"}).click();
    await page.locator("#title", {hasText:"Wartet auf dich"}).waitFor();
    const sent = page.waitForResponse(r => r.url().endsWith("/clips/bad1/retry") && r.request().method() === "POST");
    await retry.click();
    await sent;
    await page.getByRole("button", {name:"Retry render of Broken cut"}).waitFor({state:"detached"});
    assert.equal(posts.filter(line => line.startsWith("POST") && !line.endsWith("/clips/bad1/retry")).length, 0);
    await page.getByRole("button", {name:"Open clip: The bridge"}).click();
    await page.getByText("Draft held. The end of the clip is black or unreadable.").waitFor();
    assert.equal(await page.getByRole("button", {name:"Post now"}).count(), 0);
    assert.equal(await page.getByRole("button", {name:"Save TikTok draft"}).count(), 0);
    assert.equal(posts.some(line => /buffer|discord|twitch|tiktok|gemini/i.test(line)), false);
    console.log("The phone list shows every wait, retries only the failed render, and does not post.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
