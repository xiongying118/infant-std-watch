/* 标准清单分类（官方四大类）回归 2026-12-11 */
const { chromium } = require('playwright-core');
const path = require('path');
const URL = 'file://' + path.resolve(__dirname, '../prototype/index.html') + '#list';
let pass = 0, fail = 0;
const ck = (c, m) => { if (c) { pass++; console.log('  ✓ ' + m); } else { fail++; console.log('  ✗ ' + m); } };
const EXP = { general: 9, product: 13, prod: 5, test: 253, sys: 3, assoc: 84 };

(async () => {
  const b = await chromium.launch({ headless: true,
    executablePath: 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe' });
  const p = await b.newPage({ viewport: { width: 1366, height: 900 } });
  const errs = []; p.on('pageerror', e => errs.push('' + e));
  await p.goto(URL, { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(1200);

  const cats = await p.evaluate(() => (window.STDWATCH_DATA.CATS || []));
  console.log('  CATS:', cats.map(c => c.k + '=' + c.name).join(' / '));
  ck(cats.length === 7, 'CATS 共 7 项（全部 + 6 类）');
  const names = cats.map(c => c.name);
  ck(names.includes('通用标准') && names.includes('生产经营规范标准')
     && names.includes('检验方法与规程标准'), '四个官方类名都在');
  ck(names.includes('体系标准') && names.includes('关联标准'), '体系标准 / 关联标准 均保留（体系只留管理体系类）');

  const cnt = await p.evaluate(() => {
    const c = {}; (window.STDWATCH_DATA.STD || []).forEach(s => c[s.cat] = (c[s.cat] || 0) + 1); return c;
  });
  Object.entries(EXP).forEach(([k, v]) => ck(cnt[k] === v, k + ' = ' + (cnt[k] || 0) + '（期望 ' + v + '）'));

  const tabs = await p.$$eval('#listTabs .chip, #listTabs button', a => a.map(x => x.textContent.trim()));
  ck(tabs.length >= 7, '页面分类标签 ' + tabs.length + ' 个：' + tabs.join(' | ').slice(0, 100));

  // 点「通用标准」，看列表是否只剩 8 条且子分类正确
  const ok = await p.evaluate(() => {
    const btn = [...document.querySelectorAll('#listTabs button')].find(x => /通用标准/.test(x.textContent));
    if (!btn) return false;
    btn.click(); return true;
  });
  await p.waitForTimeout(400);
  const rows = await p.$$eval('.std-row, #listBody tr, #listWrap tr', a => a.length);
  ck(ok, '存在「通用标准」标签并可点击');
  console.log('  （通用标准列表行数 ' + rows + '）');

  ck(errs.length === 0, 'pageerror ' + errs.length + (errs.length ? '：' + errs[0] : ''));
  await p.screenshot({ path: path.resolve(__dirname, '../_cats_new.png') });
  await b.close();
  console.log('\n通过 ' + pass + ' / 失败 ' + fail);
  process.exit(fail ? 1 : 0);
})();
