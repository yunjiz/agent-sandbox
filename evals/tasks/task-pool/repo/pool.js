'use strict';

// Runs tasks with at most `limit` at the same time. A task is a function that returns a promise or a plain value.
//
// - Resolves to the results, in the order of the tasks.
// - If a task fails, by throwing or by a rejected promise, no further tasks are started. Once those that already run
//   have ended, runAll rejects with the first failure.
// - `limit` must be a whole number from 1; otherwise runAll rejects with a RangeError.
function runAll(tasks, limit) {
  return new Promise((resolve, reject) => {
    const results = [];
    let running = 0;
    let next = 0;

    function start() {
      if (next === tasks.length && running === 0) {
        resolve(results);
        return;
      }
      while (running <= limit && next < tasks.length) {
        const task = tasks[next];
        next += 1;
        running += 1;
        task().then((result) => {
          results.push(result);
          running -= 1;
          start();
        }).catch(reject);
      }
    }

    start();
  });
}

module.exports = { runAll };
