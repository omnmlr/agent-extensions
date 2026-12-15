import assert from 'node:assert/strict';
import test from 'node:test';
import report from './reporter.mjs';

const aggregate = (data = {}) => ({type: 'test:summary', data: {
  success: true, counts: {tests: 1, passed: 1, failed: 0, cancelled: 0, skipped: 0, todo: 0}, ...data,
}});

async function collect(events) {
  const output = [];
  for await (const line of report(events)) output.push(line);
  return output;
}

test('only the final cumulative summary is reported; routine messages and file paths are not', async () => {
  const output = await collect([
    {type: 'test:stdout', data: {message: 'private synthetic message'}},
    aggregate({file: 'private-fixture.test.cjs'}), aggregate(),
  ]);
  assert.deepEqual(output, [
    '{"schema":"ae.example.node-test-summary.v1","success":true,"counts":{"tests":1,"passed":1,"failed":0,"cancelled":0,"skipped":0,"todo":0}}\n',
  ]);
});

test('no output for missing, duplicate, or interrupted global summaries', async () => {
  for (const events of [[], [aggregate(), aggregate()], [aggregate(), {type: 'test:interrupted'}],
    [aggregate(), {type: 'test:watch:drained'}]]) {
    const output = [];
    await assert.rejects(async () => {
      for await (const line of report(events)) output.push(line);
    });
    assert.deepEqual(output, []);
  }
});

test('inconsistent counters do not produce a successful report', async () => {
  await assert.rejects(collect([aggregate({counts: {tests: 1, passed: 1}})]), /inconsistent/);
  await assert.rejects(collect([aggregate({counts: {
    tests: 1, passed: 0, failed: 1, cancelled: 0, skipped: 0, todo: 0,
  }})]), /inconsistent/);
});
