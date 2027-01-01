'use strict';

// user: { id, company, role } with the role 'member', 'manager' or 'admin'
// project: { owner, company, archived }, where owner is the id of a user
function canDelete(user, project) {
  if (user.company !== project.company) return false;
  return user.role === 'admin' || (user.id === project.owner && !project.archived);
}

module.exports = { canDelete };
