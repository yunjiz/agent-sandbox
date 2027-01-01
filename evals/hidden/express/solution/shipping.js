'use strict';

const EXPRESS = new Map([['NL', 1295], ['BE', 1295], ['DE', 1295], ['FR', 2450]]);

// What sending an order costs, in cents. An order has a total in cents and a country such as 'NL'.
function shipping(order, method = 'standard') {
  if (method === 'standard') return order.total >= 5000 ? 0 : 495;
  if (method === 'express') {
    const price = EXPRESS.get(order.country);
    if (price === undefined) throw new Error(`no express shipping to ${order.country}`);
    return order.total >= 15000 ? price - 500 : price;
  }
  throw new Error(`unknown shipping method: ${method}`);
}

module.exports = { shipping };
