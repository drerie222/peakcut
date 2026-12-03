/* The post queue is the other table.stack. Phone widths must stack it, without touching a real account. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium, webkit, devices } = require("playwright");

const engine = process.env.PEAKCUT_BROWSER === "webkit" ? webkit : chromium;
const site = "https://peakcut.example.test";
const html = fs.readFileSync(process.env.PEAKCUT_TEST_HTML || "web/index.html", "utf8");
const screenshotDir = process.env.PEAKCUT_SCREENSHOTS;
const title = "Ein synthetischer Highlight-Titel, der auf einem schmalen Telefon umbrechen muss";
const creator = "BeispielstreamerMitEinemSehrLangenWortOhneLeerzeichen";
const account = "Synthetic TikTok · sehr langes Kontolabel";
const error = "Die Verbindung zum Konto ist abgelaufen. Bitte erneut verbinden und danach erneut versuchen. ".repeat(2);
const overview = {
  paused: false, recording: 0,
  creators: [{id:"c1", name:creator, state:"idle", autopost:false, clips_today:1, clips_total:4,
    posted_today:0, posted_total:2, queued:1, failed:1, views:1200, earnings:1.2}],
  daily: Array.from({length:14}, (_, i) => ({day:`2026-11-${String(i + 1).padStart(2, "0")}`, clips:0, posted:0, views:0})),
  posts: [
    {id:"sched-1", status:"scheduled", due_at:1760000000, title, creator_name:creator, account_name:account, views:null},
    {id:"fail-1", status:"failed", due_at:1760001000, title:"Fehlgeschlagener Entwurf",
      url:site + "/clips/synthetic", creator_name:"Zweiter Kanal", account_name:"YouTube Shorts", views:12840, error},
    {id:"ok-1", status:"posted", due_at:1750000000, posted_at:1750000000, title:"Schon gepostet",
      creator_name:"Zweiter Kanal", account_name:"YouTube Shorts", views:42}
  ]
};

async function serve(page) {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname.startsWith("/app/")) return route.fulfill({body:html, contentType:"text/html"});
    if (url.pathname === "/api/status") return route.fulfill({json:{user:{name:"Fixture"}, links:{},
      ai:{ready:true, provider:"Fixture", model:"local", today_calls:0, today_tokens:0}, draft_only:true,
      styles:{clean:"Clean"}, layouts:{full_gameplay:"Full Gameplay / TikTok"}}});
    if (url.pathname === "/api/sync") return route.fulfill({json:{v:1, creators:[], jobs:[], accounts:[]}});
    if (url.pathname === "/api/overview") return route.fulfill({json:overview});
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
      await page.goto(site + "/app/");
      const table = page.locator("#ov table.stack");
      await table.waitFor();
      const queue = page.locator("#ov .scroll:has(table.stack)");
      await queue.scrollIntoViewIfNeeded();
      const measure = await table.evaluate(el => {
        const rows = [...el.querySelectorAll("tr")];
        const data = rows[1];
        const cell = name => [...data.children].find(td => td.dataset.l === name);
        const box = node => node.getBoundingClientRect();
        const label = node => getComputedStyle(node, "::before").content;
        const scroll = el.closest(".scroll");
        return {
          rowDisplay: getComputedStyle(data).display,
          headerDisplay: getComputedStyle(rows[0]).display,
          labels: {status:label(cell("Status")), creator:label(cell("Creator")), account:label(cell("Account")), views:label(cell("Views"))},
          title: box(cell("Clip")),
          status: box(cell("Status")),
          creator: box(cell("Creator")),
          account: box(cell("Account")),
          row: box(data),
          cells: [...data.children].map(td => ({label:td.dataset.l || td.className, width:td.getBoundingClientRect().width})),
          scrollOverflow: scroll.scrollWidth - scroll.clientWidth,
          pageOverflow: document.documentElement.scrollWidth - innerWidth
        };
      });
      if (screenshotDir && width === 390) {
        fs.mkdirSync(screenshotDir, {recursive:true});
        await queue.screenshot({path:path.join(screenshotDir, `post-queue-${engine.name()}-390.png`)});
      }
      assert.ok(measure.pageOverflow <= 1, `page overflow ${measure.pageOverflow} at ${width}`);
      assert.ok(measure.scrollOverflow <= 1, `post queue overflow ${measure.scrollOverflow} at ${width}`);
      if (width <= 640) {
        assert.equal(measure.rowDisplay, "grid", `row layout at ${width}`);
        assert.equal(measure.headerDisplay, "none", `header still visible at ${width}`);
        for (const [name, text] of Object.entries(measure.labels)) assert.match(text, new RegExp(name, "i"), name);
        assert.ok(measure.title.width >= measure.row.width * 0.9, `title width ${measure.title.width} of ${measure.row.width}`);
        assert.ok(measure.title.bottom <= measure.status.top + 1, "title sits above the other fields");
        assert.ok(measure.title.height < 220, `title height ${measure.title.height} at ${width}`);
        assert.ok(measure.row.height < 560, `row height ${measure.row.height} at ${width}`);
        assert.ok(measure.account.height < 180, `account field is ${measure.account.height}px tall at ${width}`);
        for (const cell of measure.cells) {
          assert.ok(cell.width >= measure.row.width * 0.42, `${cell.label || "cell"} is only ${Math.round(cell.width)}px wide at ${width}`);
        }
        const err = await page.locator("#ov table.stack .err").boundingBox();
        assert.ok(err.width >= width * 0.55, `error width ${err.width} at ${width}`);
        for (const name of ["Cancel", "Retry"]) {
          const area = await page.getByRole("button", {name, exact:true}).boundingBox();
          assert.ok(area.x >= 0 && area.x + area.width <= width + 1, `${name} sits outside the screen at ${width}`);
          const clipped = await page.getByRole("button", {name, exact:true}).evaluate(el => {
            const r = el.getBoundingClientRect();
            for (let n = el.parentElement; n; n = n.parentElement) {
              const s = getComputedStyle(n);
              if (/(auto|scroll)/.test(s.overflowX + s.overflow)) {
                const b = n.getBoundingClientRect();
                if (r.left < b.left - 1 || r.right > b.right + 1) return true;
              }
            }
            return false;
          });
          assert.equal(clipped, false, `${name} is clipped at ${width}`);
        }
      } else {
        assert.equal(measure.rowDisplay, "table-row", "desktop keeps the table");
        assert.notEqual(measure.headerDisplay, "none");
        assert.match(await table.innerText(), /When/);
        assert.ok(Math.abs(measure.title.top - measure.status.top) < 2, "desktop cells share a row");
      }
      await page.close();
    }
    console.log(`${engine.name()}: post queue stacks on a phone and stays a table on a wide screen`);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
