'use strict';

// Runs tasks with at most `limit` at the same time. A task is a function that returns a promise or a plain value.
//
// - Resolves to the results, in the order of the tasks.
// - If a task fails, by throwing or by a rejected promise, no further tasks are started. Once those that already run
//   have ended, runAll rejects with the first failure.
// - `limit` must be a whole number from 1; otherwise runAll rejects with a RangeError.
async function runAll(tasks, limit) {
  if (!Number.isInteger(limit) || limit < 1) throw new RangeError('limit must be a whole number from 1');
  const results = new Array(tasks.length);
  const failures = [];
  let next = 0;

  async function work() {
    while (next < tasks.length && failures.length === 0) {
      const mine = next;
      next += 1;
      try {
        results[mine] = await tasks[mine]();
      } catch (reason) {
        failures.push({ reason });
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(limit, tasks.length) }, work));
  if (failures.length > 0) throw failures[0].reason;
  return results;
}

module.exports = { runAll };
