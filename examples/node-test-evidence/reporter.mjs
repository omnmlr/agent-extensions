// Forward only the bounded counters from one complete, non-watch node:test run.
// This is report formatting, not proof that any particular test executed.
const fields = ['tests', 'passed', 'failed', 'cancelled', 'skipped', 'todo'];

export default async function* report(events) {
  let summary;
  for await (const event of events) {
    if (event.type === 'test:interrupted' || event.type.startsWith('test:watch:')) {
      throw new Error('A single uninterrupted test run is required');
    }
    if (event.type !== 'test:summary' || event.data?.file !== undefined) continue;
    if (summary || typeof event.data?.success !== 'boolean') {
      throw new Error('Expected one valid global test summary');
    }
    const counts = Object.fromEntries(fields.map((key) => [key, event.data.counts?.[key]]));
    if (!fields.every((key) => Number.isSafeInteger(counts[key]) && counts[key] >= 0)
        || fields.slice(1).reduce((sum, key) => sum + BigInt(counts[key]), 0n) !== BigInt(counts.tests)
        || (event.data.success && (counts.failed || counts.cancelled))) {
      throw new Error('Test summary counters are inconsistent');
    }
    summary = { schema: 'ae.example.node-test-summary.v1', success: event.data.success, counts };
  }
  if (!summary) throw new Error('No complete global test summary');
  yield `${JSON.stringify(summary)}\n`;
}
