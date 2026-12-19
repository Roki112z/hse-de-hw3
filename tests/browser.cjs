/* Сверка фактически отрисованных карточек и таблицы с отдельными SQL-запросами. */
const { chromium } = require('playwright');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');
const python = process.env.PYTHON || (process.platform==='win32' ? 'python' : 'python3');
const sql = execFileSync(python, ['-c',[
  'import json, mart',
  'db=mart.connect(readonly=True)',
  'countries=["*"]+[r[0] for r in db.execute("SELECT DISTINCT country FROM dm_quality ORDER BY 1")]',
  'expected=[]',
  'for at, in db.execute("SELECT snapshot_at FROM ops_applied_batch ORDER BY 1"):',
  ' for code in countries:',
  '  for review in (0,1):',
  '   p=dict(at=at,country=code,review=review)',
  '   rec=dict(db.execute(mart.sql("kpi.sql"),p).fetchone())',
  '   keys=[r[0] for r in db.execute("""SELECT russian_lei FROM dm_links WHERE snapshot_at=:at AND (:country=\'*\' OR country=:country) AND (:review=0 OR needs_review) ORDER BY age_days DESC,russian_lei""",p)]',
  '   expected.append(dict(p,keys=keys,**rec))',
  'print(json.dumps(expected))'
].join('\n')],{encoding:'utf8'});
const cases = JSON.parse(sql);
const capture = path.resolve('evidence');
fs.mkdirSync(capture,{recursive:true});
const file = pathToFileURL(path.resolve('build/dashboard.html')).href;
const image = name => path.join(capture,name+'.png');
(async()=>{
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL||'chrome',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:910},deviceScaleFactor:1});
    const errors = [];
    page.on('pageerror',e=>errors.push(e.message));
    page.setDefaultTimeout(7000);
    await page.goto(process.env.BI_URL || file);
    const report=[];
    const fmt = v=>v===null?'—':String(v).replace('.',',');
    async function compare(expected) {
      const actual = await page.evaluate(()=>{
        const get = id=>document.getElementById(id);
        const metric = id=>get(id).innerText.trim().replace(/\s/g,'');
        const card=id=>get(id).dataset.value===''?null:Number(get(id).dataset.value);
        return {
          cards:{links:card('links'),review_count:card('queue'),full_pct:card('rate'),avg_age:card('mean')},
          visible:['links','queue','rate','mean'].map(metric),
          keys:[...document.querySelectorAll('#rows tr[data-key]')].map(el=>el.dataset.key),
          totals:[...document.querySelectorAll('.stackrow .total')].map(x=>Number(x.textContent)),
          ageBars:[...document.querySelectorAll('.barrow')].map(x=>x.dataset.code),
          label:get('status').innerText
        };
      });
      const {at,country,review,links,full_pct,review_count,avg_age,keys} = expected;
      const sqlCards={links,review_count,full_pct,avg_age};
      assert.deepStrictEqual(actual.cards,sqlCards);
      assert.deepStrictEqual(actual.visible,[String(links),String(review_count),
        fmt(full_pct)+(links?'%':''),fmt(avg_age)+(links?'дн.':'')]);
      assert.deepStrictEqual(actual.keys,keys);
      const totals=cases.filter(r=>r.country===country && r.review===review).map(r=>r.links);
      assert.deepStrictEqual(actual.totals,totals);
      assert.equal(actual.ageBars.length,cases.filter(r=>r.at===at && r.review===review &&
        r.country!=='*' && (country==='*'||country===r.country) && r.links>0).length);
      report.push({at,country,review,sql:sqlCards,screen:actual.visible,detailKeysMatched:keys.length,chart:totals,ok:true});
    }
    const allB=cases.find(r=>r.at===cases[cases.length-1].at && r.country==='*' && r.review===0);
    await compare(allB);
    await page.screenshot({path:image('dashboard'),fullPage:true});
    await page.getByRole('checkbox').check();
    await compare(cases.find(r=>r.at===allB.at && r.country==='*' && r.review===1));
    await page.screenshot({path:image('review'),fullPage:true});
    const download=page.waitForEvent('download');
    await page.click('#csv');
    const csv=await download;
    const content=fs.readFileSync(await csv.path(),'utf8');
    assert.equal(content.trim().split(/\r?\n/).length,3);
    await page.click('.open');
    assert.ok(await page.locator('dialog').isVisible());
    await page.click('#close');
    await page.click('#reset');
    await page.click('.stackrow:first-child');
    assert.equal(await page.inputValue('#snapshot'),cases[0].at);
    await page.click('.barrow[data-code=FR]');
    assert.equal(await page.inputValue('#country'),'FR');
    await page.click('#reset');
    for (const c of cases) {
      if (c.at===allB.at && c.country==='*') continue;
      await page.selectOption('#snapshot',c.at);
      await page.selectOption('#country',c.country);
      await page.locator('#review').setChecked(Boolean(c.review));
      await compare(c);
    }
    await page.click('#reset');
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:'build/mobile.png',fullPage:true});
    assert.deepStrictEqual(errors,[]);
    fs.writeFileSync('evidence/bi-check.json',JSON.stringify({
      browser:browser.version(), playwright:require('playwright/package.json').version,
      source:process.env.BI_URL?'local HTTP':'HTML export', cases:report.length,
      csvRows:2,popup:true,chartActions:true,mobileFits:true,checks:report},null,2)+'\n');
    console.log(report.length+' filter combinations matched SQL and visible values, screenshots saved.');
  } finally {await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
