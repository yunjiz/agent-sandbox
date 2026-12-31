# Rules for agents

This repo holds many small, independent projects, one folder each: `projects/<name>/`.

- For a new project, create `projects/<name>/`. Use a short name with lowercase letters, digits and `-`.
- For an existing project, change only its own folder. Never change other projects.
- Every project needs:
  - `README.md`: what it does and how to run it
  - `tests/`: tests that check the real behaviour, including mistakes and edge cases
  - Python: `requirements.txt` (it may be empty). Tests run with pytest from the project folder.
  - JavaScript: `package.json` with a `test` script that runs `tests/`, and a committed `package-lock.json`
- Do not edit or delete existing tests to make them pass. Adding new ones is good. If the request itself changes what a test checks, update that test and say so.
- Do not change `check.sh` or this file.
- Before you finish, run `./check.sh <name>` from the top folder and fix every problem.
- Commit your work. Do not commit downloaded packages, build output or secrets.
