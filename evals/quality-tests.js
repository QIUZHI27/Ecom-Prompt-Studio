const { cases } = require('./quality-cases.json');

module.exports = async function () {
  return cases.map((c) => ({
    description: c.id + ' ' + c.title,
    vars: { id: c.id, task: c.task },
    metadata: { id: c.id, atom: c.atom },
    assert: [
      ...(c.arrayLength ? [{
        type: 'is-json',
        value: {
          type: 'array', minItems: c.arrayLength, maxItems: c.arrayLength,
          uniqueItems: true, items: { type: 'string', minLength: 1 },
        },
        metric: '成稿数量与格式',
      }] : []),
      { type: 'llm-rubric', value: c.rubric, threshold: 0.7, metric: '成稿质量' },
    ],
  }));
};
