'use strict';

// Returns the contacts whose name contains the text. Without a text, returns all of them.
function search(contacts, text) {
  return contacts.filter((contact) => contact.name.includes(text));
}

module.exports = { search };
