// 触发回归的提示词构造器：每次运行时从仓库读取 SKILL.md，
// 因此路由表或 description 一改，评测输入立刻跟着变，不需要手工同步副本。
//
// 合并后只剩一个技能：裸主图/裸详情页不再转出到别的技能，
// 而是在同一技能内走导演流程，所以断言从「技能名」改成「技能名 + 执行路径」。
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');

function read(rel) {
  return fs.readFileSync(path.join(ROOT, rel), 'utf8');
}

function splitFrontmatter(text) {
  const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (!m) return { frontmatter: '', body: text };
  const fm = m[1];
  const desc = (fm.match(/^description:\s*([\s\S]*?)$/m) || [])[1] || '';
  return {
    description: desc.trim().replace(/^["']|["']$/g, ''),
    body: text.slice(m[0].length),
  };
}

function loadSkill(name) {
  return splitFrontmatter(read(`skills/${name}/SKILL.md`));
}

module.exports = async function ({ vars }) {
  const skill = loadSkill('ecom-prompt-sop');

  const system = [
    '你是技能路由器，只做一件事：根据用户请求，从给定技能中选出唯一最匹配的一个，并选出要执行的路径与要读的文档。',
    '',
    '判定顺序：',
    '1. 先看技能的 description，判断技能是否被触发；不相关时 skill 输出 none。',
    '2. 命中后按正文「使用流程」判断走哪条路径：',
    '   - path=atom：有品类、动作或细分场景线索，按五个工位的篇目表选出唯一最匹配的原子；',
    '   - path=director：裸主图或裸详情页方案（无任何品类专项线索、无细分场景、未点名 SOP），',
    '     走「两条执行路径」一节指向的导演流程。',
    '',
    '只输出一个 JSON 对象，不要 markdown 代码块，不要解释文字：',
    '{"skill": "...", "path": "...", "doc": "...", "reason": "..."}',
    'skill 取值：ecom-prompt-sop | none',
    'path 取值：atom | director | none',
    'doc：path=atom 时填路由表里指向的原子编号（如 _atoms/a21.json）；',
    '     path=director 时填导演流程文件（references/directors/main-image.md 或 references/directors/detail-page.md）；',
    '     其他情况填空字符串。',
    '',
    '===== 技能：ecom-prompt-sop =====',
    'description: ' + skill.description,
    skill.body,
  ].join('\n');

  return [
    { role: 'system', content: system },
    { role: 'user', content: String(vars.input) },
  ];
};
