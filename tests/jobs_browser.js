/* Use with the disposable --demo stack only. Chrome and Playwright are optional. */
const { chromium } = require('playwright')
const { randomBytes } = require('node:crypto')
const assert = require('node:assert/strict')
const url = 'http://127.0.0.1:8091/'
async function visit() {
  const browser = await chromium.launch({channel:'chrome', headless:true,timeout:22000})
  try {
    const page = await browser.newPage({viewport: {width:390, height:844}})
    page.setDefaultTimeout(9000)
    // Abort before sending any forms if port 8091 belongs to a different site.
    await page.route('**/*', route => {
      if (new URL(route.request().url()).origin !== new URL(url).origin) return route.abort()
      return route.continue()
    })
    const marker = await page.request.get(url+'demo-only.txt', {maxRedirects: 0, timeout: 4000})
    assert.equal(marker.status(), 200, 'Start the isolated preview with bash deploy/demo.sh')
    assert.equal(await marker.text(), 'ApplyWeek temporary demo\n', 'Expected disposable preview')
    const user = 'lab_' + randomBytes(5).toString('hex')
    const password = randomBytes(18).toString('hex')
    await page.goto(url+'register.php')
    for (const [name,value] of Object.entries({name:'Lab student',username:user,email:user+'@example.invalid',password})) {
      await page.fill('[name="'+name+'"]', value)
    }
    await page.click('form button[type=submit]')
    await page.waitForURL(url+'login.php')
    await page.fill('[name=username]',user)
    await page.fill('[name=password]',password)
    await page.click('form button[type=submit]')
    await page.waitForURL(url+'dashboard.php')
    await page.goto(url+'jobs.php')
    assert.ok((await page.context().cookies(url)).some(cookie=>cookie.name==='AW_DEMO_SESSION'))
    const rows = await page.locator('.job').evaluateAll(nodes => nodes.map(card => ({
      id:card.id, agency:card.querySelector('.agency').textContent.trim(),
      level:card.querySelector('.level').textContent.trim(),title:card.querySelector('h3').textContent.trim()
    })))
    assert.ok(rows.length>0)
    const row=rows[0]
    const keyword=row.id.replace('job-','')
    const results=()=>page.locator('.job:visible').evaluateAll(nodes=>nodes.map(node=>node.id))
    async function find(term,agency,level,selected){
      await page.fill('#keyword',term)
      await page.selectOption('#agency',agency)
      await page.selectOption('#level',level)
      await page.click('#filters button[type=submit]')
      assert.deepEqual(await results(),selected.map(card=>card.id))
      assert.equal(await page.isVisible('#no-matches'),selected.length===0)
    }
    for(const width of [320,390,768,1366]){
      await page.setViewportSize({width,height:850})
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
      await find(keyword,'','',[row])
      await find('',row.agency,'',rows.filter(r=>r.agency===row.agency))
      await find('','',row.level,rows.filter(r=>r.level===row.level))
      await find(row.title.toLowerCase(),row.agency,row.level,rows.filter(r=>r.level===row.level&&r.agency===row.agency&&r.title.toLowerCase().includes(row.title.toLowerCase())))
      await find('impossible-'+user,'','',[])
      await page.click('#clear')
      assert.equal((await results()).length,rows.length)
      console.log('PASS',width,'px, ID, agency, level, combined search, no matches and reset')
    }
    await find(keyword,'','',[row])
    await page.click('#'+row.id+' button[value=saved]')
    await page.waitForURL(/notice=saved/)
    assert.deepEqual(await results(), [row.id])
    await page.goto(url+'plan.php')
    await page.click('#'+row.id+' button[value=applied]')
    await page.waitForURL(/notice=applied/)
    await page.goto(url+'plan.php?view=history')
    assert.deepEqual(await results(), [row.id])
    await page.click('.logout')
    await page.waitForURL(url+'login.php')
    await page.goto(url+'plan.php')
    assert.equal(page.url(), url+'login.php')
    console.log('PASS saved filter after redirect, My plan, history, logout and redirect')
  } finally { await browser.close() }
}
visit().catch(error => {
  console.error(error.message)
  process.exitCode = 1
})
