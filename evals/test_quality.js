const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const build = require('./quality-prompt');
const tests = require('./quality-tests');
const { cases } = require('./quality-cases.json');
const root = path.resolve(__dirname, '../skills/ecom-prompt-sop');
const read = file => fs.readFileSync(path.join(root, file), 'utf8').replaceAll('\r\n', '\n');

test('每个质量用例只加载指定参考资料，评分规则不进入生成上下文', async () => {
  const suite = await tests();
  assert.equal(new Set(suite.map(t => t.vars.id)).size, cases.length);
  for (const t of suite) {
    const c = cases.find(item => item.id === t.vars.id);
    const [system, user] = await build(t);
    assert.deepEqual(user, { role: 'user', content: c.task });
    const text = system.content.replaceAll('\r\n', '\n');
    assert.ok(text.startsWith(read('SKILL.md')));
    assert.ok(!text.includes(c.rubric));
    for (const key of [c.atom, ...(c.also || [])]) {
      const source = key.startsWith('director-')
        ? read('references/directors/' + (key === 'director-main' ? 'main-image' : 'detail-page') + '.md')
        : JSON.parse(read('references/_atoms/' + key + '.json')).source_text;
      assert.equal(text.split(source).length, 2, key);
    }
    assert.equal(text.includes(read('references/_brand-lock.md')), Boolean(c.series));
    assert.ok(text.includes('## 通用要求'));
    assert.equal(t.assert.some(a => a.type === 'is-json'), Boolean(c.arrayLength));
  }
});

test('拒绝未知用例', async () => {
  await assert.rejects(build({ vars: { id: '../bad' } }), /未知质量用例/);
});
