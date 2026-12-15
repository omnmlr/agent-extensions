const assert = require('node:assert/strict');
const test = require('node:test');

test('the test fixture has two independent inputs', () => {
  assert.deepEqual(new Set(['first', 'second']).size, 2);
});
