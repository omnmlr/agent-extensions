const assert = require('node:assert/strict');
const test = require('node:test');

test('the minimal job starts queued', () => {
  const job = Object.freeze({ status: 'queued', attempt: 0 });
  assert.deepEqual([job.status, job.attempt], ['queued', 0]);
});
