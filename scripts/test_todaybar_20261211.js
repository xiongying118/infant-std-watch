/* 今日更新条回归（2026-12-11） */
const { chromium } = require('playwright-core');
const path = require('path');
const URL = 'file://' + path.resolve(__dirname, '../prototype/index.html') + '#home';
let pass = 0, fail = 0;
const ck = (c, m) => { if (c) { pass++; console.log('  ✓ ' + m); } else { fail++; console.log('  ✗ ' + m); } };

(async () => {
  const b = await chromium.launch({ headless: true,
    executablePath: 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe' });
  const p = await b.newPage({ viewport: { width: 1366, height: 900 } });
  const errs = []; p.on('pageerror', e => errs.push('' + e));
  await p.goto(URL, { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(1200);

  const td = await p.evaluate(() => (window.STDWATCH_DATA.RUNSTATE || {}).today || null);
  ck(td && td.nNew >= 2, '数据层 RUNSTATE.today.nNew = ' + (td ? td.nNew : 'null'));
  ck(td && (td.new || []).some(x => x.no === 'GB 2762-2026'), '今日新增含 GB 2762-2026');

  const bar = await p.$('#todayBar');
  ck(!!bar, '#todayBar 存在');
  const vis = await p.evaluate(() => {
    const e = document.querySelector('#todayBar');
    return e && !e.classList.contains('hide') && e.getBoundingClientRect().height > 20;
  });
  ck(vis, '今日更新条可见');

  const txt = await p.textContent('#todayBar');
  ck(/今日有更新/.test(txt), '文案：' + txt.replace(/\s+/g, ' ').slice(0, 60));
  ck(/新增 2 项标准/.test(txt), '写明新增 2 项标准');
  ck(/GB 2762-2026/.test(txt), '列出 GB 2762-2026');
  ck(/下[次]?\s*12-12|06:07/.test(txt), '显示下次检查时间');

  // 明细
  await p.click('#todayBar .btn');
  await p.waitForTimeout(400);
  const body = await p.textContent('#dlgHost .dlg-b');
  ck(/今日更新明细/.test(await p.textContent('#dlgHost .dlg-h')), '明细弹窗标题正确');
  ck(/GB 5009\.3-2026/.test(body), '明细含 GB 5009.3-2026');
  ck(await p.$('#dlgHost .dlg-b a') !== null, '明细里的标准号可点（链接到官方）');
  await p.click('#dlgHost .dlg-f .btn');

  // 位置：应在 KPI 卡之上
  const order = await p.evaluate(() => {
    const bar = document.querySelector('#todayBar');
    const grid = document.querySelector('.grid.g4.kpi4');
    return !!(bar && grid && (bar.compareDocumentPosition(grid) & Node.DOCUMENT_POSITION_FOLLOWING));
  });
  ck(order, '今日更新条在四张 KPI 卡上方');

  ck(errs.length === 0, 'pageerror ' + errs.length + (errs.length ? '：' + errs[0] : ''));

  // 手机
  await p.setViewportSize({ width: 390, height: 800 });
  await p.waitForTimeout(400);
  const mob = await p.evaluate(() => {
    const e = document.querySelector('#todayBar');
    const r = e.getBoundingClientRect();
    return { w: r.width, sw: document.documentElement.clientWidth, over: r.right > document.documentElement.clientWidth + 1 };
  });
  ck(!mob.over, '手机端不横向溢出（' + Math.round(mob.w) + 'px / ' + mob.sw + 'px）');
  await p.screenshot({ path: path.resolve(__dirname, '../_todaybar_m.png') });

  await b.close();
  console.log('\n通过 ' + pass + ' / 失败 ' + fail);
  process.exit(fail ? 1 : 0);
})();
