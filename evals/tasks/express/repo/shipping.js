'use strict';

// What sending an order costs, in cents. An order has a total in cents and a country such as 'NL'.
function shipping(order, method = 'standard') {
  if (method === 'standard') return order.total >= 5000 ? 0 : 495;
  throw new Error(`unknown shipping method: ${method}`);
}

module.exports = { shipping };
