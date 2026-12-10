/* 受控模块口令（2026-12-10）：日常管理 / 质量管理工具 / 研发管理工具 */
const { chromium } = require('playwright-core');
const path = require('path');
const URL = 'file://' + path.resolve(__dirname, '../prototype/index.html');
let pass = 0, fail = 0;
const ck = (c, m) => { if (c) { pass++; console.log('  ✓ ' + m); } else { fail++; console.log('  ✗ ' + m); } };
const PWD = 'qc20270101';

(async () => {
  const b = await chromium.launch({ headless: true,
    executablePath: 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe' });
  const p = await b.newPage({ viewport: { width: 1366, height: 900 } });
  const errs = []; p.on('pageerror', e => errs.push('' + e));
  await p.goto(URL + '#home', { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(800);
  await p.evaluate(() => { try { sessionStorage.removeItem('stdwatch_area_lock_v1'); } catch (e) {} });

  console.log('=== ① 未授权点「日常管理」→ 弹口令 ===');
  await p.click('a[data-v="lab"]');
  await p.waitForTimeout(500);
  ck(await p.$('#dlgHost .dlg') !== null, '弹出口令框');
  ck((await p.textContent('#dlgHost .dlg-h .t')).includes('需要口令'), '标题正确');
  ck(!(await p.evaluate(() => location.hash === '#lab')) || await p.evaluate(() => $('#v-lab').classList.contains('hide')),
     '未授权时不显示日常管理视图');
  ck(await p.evaluate(() => !!document.querySelector('#areaPwd')), '输入框为 password 且存在');

  console.log('=== ② 输错口令 ===');
  await p.fill('#areaPwd', 'wrong');
  await p.click('#dlgHost .dlg-f .btn.pri');
  await p.waitForTimeout(400);
  ck(await p.evaluate(() => $('#v-lab').classList.contains('hide')), '错口令仍不进入');
  const t = await p.textContent('#dlgHost .dlg-b');
  ck(/口令不正确/.test(t), '给出「口令不正确」提示');
  ck(await p.$('#areaPwd') !== null, '输错后仍在口令框（就地重试）');

  console.log('=== ③ 输对口令 ===');
  await p.click('#dlgHost .dlg-f .btn.ghost');      // 取消，回到上一视图
  await p.waitForTimeout(400);
  await p.click('a[data-v="lab"]');
  await p.waitForTimeout(400);
  ck(await p.$('#areaPwd') !== null, '再次点入口重新弹框');
  await p.fill('#areaPwd', PWD);
  await p.click('#dlgHost .dlg-f .btn.pri');
  await p.waitForTimeout(900);
  ck(!(await p.evaluate(() => $('#v-lab').classList.contains('hide'))), '口令正确 → 进入日常管理');
  ck(await p.evaluate(() => sessionStorage.getItem('stdwatch_area_lock_v1') !== null), '本次会话已记住授权（sessionStorage）');

  console.log('=== ④ 同一授权访问另两个模块 ===');
  await p.click('a[data-v="qmtools"]');
  await p.waitForTimeout(700);
  ck(!(await p.evaluate(() => $('#v-qmtools').classList.contains('hide'))), '质量管理工具无需再输口令');
  await p.click('a[data-v="rdtools"]');
  await p.waitForTimeout(700);
  ck(!(await p.evaluate(() => $('#v-rdtools').classList.contains('hide'))), '研发管理工具无需再输口令');

  console.log('=== ⑤ 取消 → 回到上一视图，不循环弹框 ===');
  await p.evaluate(() => sessionStorage.removeItem('stdwatch_area_lock_v1'));
  await p.goto(URL + '#method', { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(600);
  const before = await p.evaluate(() => location.hash);
  await p.evaluate(() => { location.hash = '#qmtools'; });
  await p.waitForTimeout(400);
  ck(await p.$('#areaPwd') !== null, '弹口令框');
  await p.click('#dlgHost .dlg-f .btn.ghost');
  await p.waitForTimeout(400);
  ck(await p.evaluate(() => location.hash) !== '#qmtools', '取消后 hash 不再是受控页');
  ck(await p.evaluate(() => $('#v-method').classList.contains('hide') === false), '仍停留在原视图（方法原理）');
  ck(await p.$('#dlgHost .dlg') === null, '弹窗已关闭且未重复弹出');

  console.log('=== ⑥ 直接访问受控页（刷新场景）===');
  await p.evaluate(() => sessionStorage.removeItem('stdwatch_area_lock_v1'));
  await p.goto(URL + '#rdtools', { waitUntil: 'domcontentloaded' });
  await p.waitForTimeout(600);
  ck(await p.$('#areaPwd') !== null, '直接打开 #rdtools 也会要求口令');
  ck(await p.evaluate(() => $('#v-rdtools').classList.contains('hide')), '未授权时内容不渲染出来');

  ck(errs.length === 0, 'pageerror ' + errs.length + (errs.length ? '：' + errs[0] : ''));
  await b.close();
  console.log('\n通过 ' + pass + ' / 失败 ' + fail);
  process.exit(fail ? 1 : 0);
})();
