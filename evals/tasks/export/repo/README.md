# Export

`python export.py customers.json > customers.csv` runs every night. Our partner reads the file with a normal CSV reader
(RFC 4180, but with plain `\n` line ends) and mails us their log, see `logs/`.
