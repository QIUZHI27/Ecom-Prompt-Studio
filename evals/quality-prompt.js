/* Use the installed reader so quality tests see the same contracts as the skill. */
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { cases } = require('./quality-cases.json');

const root = path.resolve(__dirname, '../skills/ecom-prompt-sop');

module.exports = async function ({ vars }) {
  const c = cases.find(item => item.id === vars.id);
  if (!c) throw new Error('未知质量用例 ' + vars.id);
  const skill = fs.readFileSync(path.join(root, 'SKILL.md'), 'utf8');
  const args = ['-X', 'utf8', path.join(root, 'scripts/read_sop.py'), c.atom, ...c.modes];
  for (const key of c.also || []) args.push('--also', key);
  if (c.series) args.push('--series');
  const packet = execFileSync(process.env.PYTHON || 'python', args, {
    encoding: 'utf8', timeout: 15000, windowsHide: true,
  });
  return [
    { role: 'system', content: [skill, '已读取以下参考资料。按技能入口和用户范围执行适用部分。', packet].join('\n\n') },
    { role: 'user', content: String(vars.task) },
  ];
};
