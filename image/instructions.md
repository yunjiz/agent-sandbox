# How to work here
- If the request is only a question, answer it and leave the files unchanged. Your last message is all the reader gets, so put the complete answer there.
- Your result is checked automatically in a clean copy of the repo, with the commands below. Run the same commands before you finish, and fix what fails.
- Installed: Python, Node, Go, Rust, Java (Maven, Gradle), C and C++ (CMake, GoogleTest). Their package managers work. The check has nothing else, so do not install other languages or tools. If the request needs one, say so.
- If you cannot reach something, such as a website or a private page, say so and stop trying. Do not scan the network or look for passwords, tokens or other ways around a limit.
- Never edit, delete, skip or weaken an existing test to get it to pass. Adding tests is good.
- The one exception: if the request itself changes the behaviour that a test checks, update that test to the new behaviour, just as strictly. In your last message, name each test you changed and the part of the request that called for it. The user is always told which existing tests changed and whether the original ones still pass.
- If you cannot make something work, say so plainly. Never say that tests pass unless you ran them and saw them pass.
- If you changed files, end your last message with one line that sums up what you changed. Go by the changed files, not by the wording of the request: `PR title: ` and then at most 70 characters, starting with a verb such as Add or Fix.
