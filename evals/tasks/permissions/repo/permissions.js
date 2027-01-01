'use strict';

// user: { id, company, role } with the role 'member', 'manager' or 'admin'
// project: { owner, company, archived }, where owner is the id of a user
function canDelete(user, project) {
  return true;
}

module.exports = { canDelete };
