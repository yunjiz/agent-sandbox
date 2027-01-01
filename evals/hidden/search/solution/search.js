'use strict';

// Returns the contacts whose name contains the text. Without a text, returns all of them.
function search(contacts, text) {
  const plain = (s) => (s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
  const wanted = plain(text).split(/\s+/);
  return contacts.filter((contact) => {
    const all = plain(`${contact.name} ${contact.email}`);
    return wanted.every((word) => all.includes(word));
  });
}

module.exports = { search };
